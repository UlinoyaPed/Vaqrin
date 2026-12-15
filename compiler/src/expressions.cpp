#include "compiler_internal.hpp"

#include <llvm/IR/CFG.h>
#include <llvm/Support/SaveAndRestore.h>

#include <charconv>
#include <limits>

namespace vqr::detail {

// Parsing an annotation does not lower the lambda body or evaluate a
// capture. Inference and final lowering must agree on this same signature.
struct LambdaAnnotations {
  std::vector<Type *> parameters;
  std::vector<unsigned> moves, owned;
  Type *result;
};

template <typename Resolve>
LambdaAnnotations lambdaAnnotations(const Ast &n, Type *expected, Resolve resolve) {
  if (expected && (expected->cAbi || expected->parts.size() != n->parameters.size() + 1))
    fail(n->span, "lambda signature does not match its context");
  LambdaAnnotations signature{{}, {}, {}, n->type ? resolve(n->type) : expected ? expected->parts.back() : nullptr};
  for (unsigned i = 0; i < n->parameters.size(); ++i) {
    const auto &param = n->parameters[i];
    auto *t = param.type ? resolve(param.type) : expected ? expected->parts[i] : nullptr;
    if (!t) fail(param.span, "lambda parameter requires a type or a function type context");
    if (param.type && scopedCallableInput(t) && parameterMode(param.type) != t->parameterMode)
      fail(param.span, "a scoped callable loan requires a matching explicit parameter mode", "E230");
    if (expected && t != expected->parts[i])
      fail(param.span, "lambda parameter does not match its context", "E201");
    signature.parameters.push_back(t);
    const auto mode = param.type ? parameterMode(param.type)
                                : expected ? callableParameterMode(expected, i) : ParameterMode::Value;
    if (mode == ParameterMode::Move) signature.moves.push_back(i);
    if (mode == ParameterMode::Owned) signature.owned.push_back(i);
  }
  if (expected && (expected->moveParameters != signature.moves || expected->ownedParameters != signature.owned))
    fail(n->span, "lambda ownership parameter mode does not match its context", "E201");
  return signature;
}

template <typename Resolve>
Type *standaloneLambdaType(Program &p, const Ast &n, Resolve resolve) {
  if (n->kind != NodeKind::Lambda || !n->children.empty() || !n->type ||
      !std::ranges::all_of(n->parameters, [](const auto &param) { return bool(param.type); }))
    return nullptr;
  auto signature = lambdaAnnotations(n, nullptr, resolve);
  // Borrow-return contracts can depend on the expected callable. Do
  // not guess a source or an environment-backed closure type.
  if (p.hasReference(signature.result) ||
      (p.checkedViewResult(signature.result) && std::ranges::any_of(signature.parameters,
          [&](Type *param) { return p.viewContractSource(param); })))
    return nullptr;
  signature.parameters.push_back(signature.result);
  return p.aggregate(Kind::Function, signature.parameters, 0, false, std::move(signature.moves),
                     false, std::move(signature.owned));
}

Type *Body::referenceHint(const Ast &n) {
  if (n->kind == NodeKind::Name) {
    auto id = findLocal(n->text);
    // Do not let inference smuggle a call-only loan into a Value binder.
    if (id >= 0 && locals[id].reference && !scopedCallableInput(locals[id].reference))
      return locals[id].reference;
  }
  return hint(n);
}

Type *Body::explicitAggregateType(const Ast &n) {
  if (n->children.size() == n->names.size()) return nullptr;
  auto target = n->children.front();
  std::vector<Ast> args;
  if (target->kind == NodeKind::Generic) {
    args.assign(target->children.begin() + 1, target->children.end());
    target = target->children.front();
  }
  return p.named(path(target), lexicalFile(), target->span, generics, args, visibleConstants(), target->span);
}

// Conformance validation has already checked visibility, receiver mode,
// index type and pointer result. Never grant indexing by method name alone.
static Type *indexContract(Type *type, bool writable, Span span) {
  Type *selected = nullptr;
  for (const auto &[interface, methods] : type->conformances) {
    const auto access = indexAccess(interface->def);
    if (access == IndexAccess::None || (writable && access != IndexAccess::Write)) continue;
    if (selected && selected->parts != interface->parts)
      fail(span, "ambiguous indexing contracts with different index or element types", "E201");
    selected = interface;
  }
  return selected;
}

bool Body::requestsWritableIndex(const Ast &index) const {
  for (auto *node = writablePath; node;) {
    if (node == index.get()) return true;
    if (node->kind != NodeKind::Index && node->kind != NodeKind::Member &&
        !(node->kind == NodeKind::Unary && (node->text == "post?" || node->text == "post!"))) break;
    node = node->children.front().get();
  }
  return false;
}

static bool isStandardVec(const Type *type) {
  return type->kind == Kind::Class && type->def.file->standard &&
         type->def.file->package == "coll" && type->def.decl->name == "Vec";
}

const std::vector<std::string> *Body::packElements(std::string_view name) const {
  if (!activePack || firstVisibleScope != 0 || name != activePack->expandedPackName ||
      findLocal(name) >= 0) return nullptr;
  return &activePack->expandedPackElements;
}

Ast Body::expandPackArguments(const Ast &call) {
  if (call->children.empty() || !call->children.back() ||
      call->children.back()->kind != NodeKind::PackExpansion) return {};
  const auto &marker = call->children.back();
  auto argument = marker->children.front();
  auto element = argumentExpression(argument);
  const bool moving = element->kind == NodeKind::Move;
  if (moving) element = element->children.front();
  const auto *elements = element->kind == NodeKind::Name ? packElements(element->text) : nullptr;
  if (!elements) fail(marker->span, "pack expansion requires a value pack", "E230");
  const auto sourceMode = parameterMode(activePack->expandedPackType);
  // Check the source's permission even when expansion has no elements.
  if (moving && (sourceMode == ParameterMode::In || sourceMode == ParameterMode::Mut))
    fail(marker->span, "cannot move from a borrowed value pack", "E230");
  if (argumentMode(argument) == ParameterMode::Mut && sourceMode == ParameterMode::In)
    fail(marker->span, "writable expansion requires a writable value pack", "E230");
  auto expanded = std::make_shared<Node>(*call);
  expanded->children.pop_back();
  for (const auto &key : *elements) {
    auto name = std::make_shared<Node>(*element);
    name->text = key;
    Ast value = name;
    if (moving) {
      value = std::make_shared<Node>(*argumentExpression(argument));
      value->children = {name};
    }
    if (argument->kind == NodeKind::Argument) {
      auto mode = std::make_shared<Node>(*argument);
      mode->children = {value};
      value = mode;
    }
    expanded->children.push_back(value);
  }
  return expanded;
}

// An entirely unsuffixed floating arithmetic expression can take the
// precision of its context. A concrete leaf fixes its own precision.
static bool contextualFloat(const Ast &node) {
  if (node->kind == NodeKind::Number) {
    const auto literal = parseNumber(node->text);
    return literal.floating && literal.suffix.empty();
  }
  if (node->kind == NodeKind::Unary && node->text == "-")
    return contextualFloat(node->children.front());
  if (node->kind != NodeKind::Binary) return false;
  const auto &op = node->text;
  return (op == "+" || op == "-" || op == "*" || op == "/" || op == "%") &&
         contextualFloat(node->children[0]) && contextualFloat(node->children[1]);
}

static Type *literalNumericContext(const Ast &node, Type *target) {
  if (!target) return nullptr;
  if (target->kind == Kind::Int && mathInteger(node)) return target;
  if (target->kind == Kind::Float && contextualFloat(node)) return target;
  return nullptr;
}

enum class ExplicitConversionResult { None, Value, Checked };

// Direct source-level conversions whose result shape is fixed by the
// explicit type argument. Operand legality remains a lowering check.
static ExplicitConversionResult explicitConversionResult(std::string_view name) {
  if (name == "bitCast" || name == "ptrFromInt" || name == "ptrCast" || name == "constCast")
    return ExplicitConversionResult::Value;
  if (name == "truncToInt" || name == "roundToInt")
    return ExplicitConversionResult::Checked;
  return ExplicitConversionResult::None;
}

static bool ownBoxMember(Type *type, std::string_view member) {
  return type->kind == Kind::Box && (member == "asPtr" || member == "intoInner");
}

static bool dotDereferencesHandle(Type *type, std::string_view member, bool pointerOffset) {
  return (type->kind == Kind::Pointer && !pointerOffset) ||
         (type->kind == Kind::Box && !ownBoxMember(type, member));
}

Type *Body::hint(const Ast &n) {
  if (!n) return p.voidTy;
  switch (n->kind) {
  case NodeKind::Number: {
    auto number = parseNumber(n->text);
    return number.suffix.empty() ? nullptr : p.named(number.suffix, lexicalFile(), n->span);
  }
  case NodeKind::Boolean:
    return p.boolTy;
  case NodeKind::Text:
    return p.textTy;
  case NodeKind::Character:
    return p.charTy;
  case NodeKind::Name: {
    if (packElements(n->text)) return nullptr;
    int local = findLocal(n->text);
    if (local >= 0) return locals[local].type;
    if (defaultInitializerConstants)
      if (auto constant = defaultInitializerConstants->find(n->text);
          constant != defaultInitializerConstants->end()) return constant->second.first;
    if (owner && findLocal("self") >= 0)
      for (const auto &field : owner->fields)
        if (field.decl->name == n->text) return field.type;
    auto defs = p.resolve(lexicalFile(), n->text, n->span);
    if (defs.size() == 1 && defs[0].decl->kind == DeclKind::Global) return p.global(defs[0]).type;
    if (defs.size() == 1 && defs[0].decl->kind == DeclKind::Function && defs[0].decl->generics.empty() &&
        !defs[0].decl->comptime && !hasComptimeParameters(*defs[0].decl) && !hasValuePack(*defs[0].decl))
      return p.signature(p.function(defs[0]));
    return nullptr;
  }
  case NodeKind::Fields:
    return explicitAggregateType(n);
  case NodeKind::If: {
    // Only use evidence available in the current lexical scope. A branch
    // with declarations may shadow an outer name used by its tail.
    auto branchType = [&](const Ast &branch) -> Type * {
      if (!branch || branch->kind != NodeKind::Block || !branch->children.empty() || !branch->tail)
        return nullptr;
      return hint(branch->tail);
    };
    auto *yes = branchType(n->children[1]);
    return yes && yes == branchType(n->children[2]) ? yes : nullptr;
  }
  case NodeKind::Block:
    if (n->text == "interpolation") return p.aggregate(Kind::Result, {p.textTy});
    return n->tail ? hint(n->tail) : nullptr;
  case NodeKind::Move:
    return hint(n->children[0]);
  case NodeKind::New:
    // The declared allocation type fixes the result independently of
    // constructor overloads or the allocator. Do not lower either here.
    return p.aggregate(Kind::Result, {p.box(parseType(n->type))});
  case NodeKind::Unary: {
    auto *t = hint(n->children[0]);
    if (n->text == "!") return p.boolTy;
    if (!t) return nullptr;
    if (n->text == "*")
      return t->kind == Kind::Pointer || t->kind == Kind::Box || t->kind == Kind::Reference ? t->parts[0]
                                                                                            : nullptr;
    if (n->text == "post!") return t->kind == Kind::Result ? t->parts[0] : nullptr;
    if (n->text == "post?") return t->kind == Kind::Optional ? t->parts[0] : nullptr;
    if (n->text == "raw" && n->children[0]->kind == NodeKind::Name) {
      int i = findLocal(n->children[0]->text);
      if (i >= 0) return p.pointer(t, !locals[i].writable);
    }
    return n->text == "raw" ? nullptr : t;
  }
  case NodeKind::Compare:
    return p.boolTy;
  case NodeKind::Binary: {
    auto operation = std::string_view(n->text);
    if (operation == "&&" || operation == "||" || operation == "==" || operation == "!=")
      return p.boolTy;
    auto *left = hint(n->children[0]);
    if (operation == "catch" || operation == "orelse") return left;
    if (operation == ".." || operation == "..=") return nullptr;
    if (operation.starts_with("<<") || operation == ">>")
      return left && left->kind == Kind::Int ? left : nullptr;
    auto *right = hint(n->children[1]);
    if (!left || !right)
      return left ? literalNumericContext(n->children[1], left)
                  : literalNumericContext(n->children[0], right);
    if (left == right && left->kind == Kind::Float) return left;
    if (left == right && left->kind == Kind::Int) return left;
    return nullptr;
  }
  case NodeKind::Member: {
    // A projection supplies type evidence without evaluating its base.
    // Access and initialization are still checked when lowering the place.
    const auto &source = n->children.front();
    auto target = source->kind == NodeKind::Generic ? source->children.front() : source;
    auto qualifier = path(target);
    if (!qualifier.empty() && findLocal(qualifier.substr(0, qualifier.find('.'))) < 0) {
      auto defs = p.resolve(lexicalFile(), qualifier, n->span);
      if (defs.size() == 1 && (defs[0].decl->kind == DeclKind::Enum ||
                               defs[0].decl->kind == DeclKind::Alias)) {
        std::vector<Ast> args;
        if (source != target) args.assign(source->children.begin() + 1, source->children.end());
        if (args.size() != defs[0].decl->generics.size()) return nullptr;
        auto *type = p.named(qualifier, lexicalFile(), n->span, generics, args, visibleConstants(), target->span);
        if (type->kind != Kind::Enum) return nullptr;
        p.ensureSized(type, n->span);
        auto variant = std::ranges::find(type->variants, n->text, &Variant::name);
        return variant != type->variants.end() && variant->fields.empty() ? type : nullptr;
      }
      if (source == target && !p.import(lexicalFile(), qualifier).empty()) {
        auto members = p.resolve(lexicalFile(), qualifier + "." + n->text, n->span);
        if (members.size() == 1 && members[0].decl->kind == DeclKind::Global)
          return p.global(members[0]).type;
        return nullptr;
      }
    }
    auto *base = hint(source);
    if (!base) return nullptr;
    if (base->kind == Kind::Pointer || base->kind == Kind::Box) base = base->parts.front();
    if (base->kind == Kind::Tuple) {
      unsigned index;
      auto end = n->text.data() + n->text.size();
      auto [last, error] = std::from_chars(n->text.data(), end, index);
      return error == std::errc{} && last == end && index < base->parts.size()
                 ? base->parts[index] : nullptr;
    }
    if (base->kind != Kind::Class) return nullptr;
    p.ensureSized(base, n->span);
    for (const auto &field : base->fields)
      if (field.decl->name == n->text && (field.decl->visible || owner == base)) return field.type;
    return nullptr;
  }
  case NodeKind::Index:
  case NodeKind::Slice: {
    auto *base = hint(n->children[0]);
    if (!base) return nullptr;
    if (n->kind == NodeKind::Index && base->kind == Kind::Class) {
      p.ensureSized(base, n->span);
      if (auto *contract = indexContract(base, false, n->span)) return contract->parts[1];
    }
    if (base->kind != Kind::Array && base->kind != Kind::Slice) return nullptr;
    if (n->kind == NodeKind::Index) return base->parts[0];
    if (base->kind == Kind::Slice) return base;
    auto source = n->children[0];
    if (source->kind == NodeKind::Unary && source->text == "*") {
      auto *pointer = hint(source->children[0]);
      if (pointer && pointer->kind == Kind::Pointer) return p.slice(base->parts[0], pointer->readOnly);
    }
    int i = source->kind == NodeKind::Name ? findLocal(source->text) : -1;
    return p.slice(base->parts[0], i < 0 || !locals[i].writable);
  }
  case NodeKind::Call: {
    if (auto expanded = expandPackArguments(n)) return hint(expanded);
    auto callee = n->children[0];
    ArrayRef<Ast> typeArguments;
    if (callee->kind == NodeKind::Generic) {
      typeArguments = ArrayRef<Ast>(callee->children).drop_front();
      callee = callee->children.front();
    }
    if (callee->kind == NodeKind::Name && typeArguments.empty()) {
      if (const auto local = findLocal(callee->text); local >= 0) {
        // A local callable shadows package functions and intrinsics. Its
        // existing signature is type evidence, without reading its value.
        auto *type = locals[local].type;
        if (type->kind != Kind::Function && type->kind != Kind::Closure) return nullptr;
        const auto &signature = type->kind == Kind::Closure ? type->callable : type->parts;
        return signature.size() == n->children.size() ? signature.back() : nullptr;
      }
    }
    const auto hasPackCandidate = [](const std::vector<Definition> &defs) {
      return std::ranges::any_of(defs, [](const Definition &def) { return hasValuePack(*def.decl) || hasTypePack(*def.decl); });
    };
    auto probeCall = [&](const std::vector<Definition> &defs, Type *declaring,
                         std::optional<ValueAt> receiver = std::nullopt) -> Type * {
      return invoke(n, defs, std::vector<Ast>(typeArguments.begin(), typeArguments.end()),
                    receiver, declaring, false, nullptr, true).type;
    };
    // Factory calls have a different result than their declared Item. Reuse
    // the overload solver without executing or lowering argument expressions.
    auto factoryName = path(callee);
    if (!factoryName.empty() && findLocal(factoryName.substr(0, factoryName.find('.'))) < 0) {
      if (p.isCoreTuple(lexicalFile(), factoryName)) {
        if (n->children.size() < 2 || n->text == "#") return nullptr;
        if (!typeArguments.empty()) {
          if (typeArguments.size() + 1 != n->children.size()) return nullptr;
          return p.named(factoryName, lexicalFile(), n->span, generics,
                         std::vector<Ast>(typeArguments.begin(), typeArguments.end()), visibleConstants());
        }
        std::vector<Type *> items;
        for (const auto &argument : ArrayRef<Ast>(n->children).drop_front()) {
          if (!argumentModeMatches(argument, ParameterMode::Value)) return nullptr;
          auto *item = hint(argument);
          if (!item) return nullptr; // Preserve contextual literal inference.
          items.push_back(item);
        }
        for (auto *item : items) p.ensureSized(item, n->span);
        return p.aggregate(Kind::Tuple, std::move(items));
      }
      auto defs = p.resolve(lexicalFile(), factoryName, n->span);
      if (defs.size() == 1 && defs[0].decl->kind == DeclKind::Class && n->text.empty()) {
        if (!typeArguments.empty() && typeArguments.size() != defs[0].decl->generics.size()) return nullptr;
        auto *object = typeArguments.empty()
            ? inferClassConstruction(n, defs[0], nullptr, false)
            : p.named(factoryName, lexicalFile(), n->span, generics,
                      std::vector<Ast>(typeArguments.begin(), typeArguments.end()), visibleConstants());
        return object ? constructorHint(n, object) : nullptr;
      }
      if (hasPackCandidate(defs) &&
          std::ranges::all_of(defs, [](const Definition &def) { return def.decl->kind == DeclKind::Function; }))
        return probeCall(defs, nullptr);
      if (!defs.empty() && std::ranges::all_of(defs, [](const Definition &def) { return def.decl->generator; }))
        return invoke(n, defs, std::vector<Ast>(typeArguments.begin(), typeArguments.end()),
                      std::nullopt, nullptr, false, nullptr, true).type;
    }
    if (std::ranges::any_of(typeArguments, [](const Ast &argument) {
            return argument->kind != NodeKind::TypeName && argument->kind != NodeKind::TypePrefix &&
                   argument->kind != NodeKind::TypeArray && argument->kind != NodeKind::TypeTuple &&
                   argument->kind != NodeKind::TypeFunction && argument->kind != NodeKind::Name;
        }))
      return nullptr;
    auto canHint = [&](const Decl &definition) {
      return definition.generics.size() == typeArguments.size() && !hasComptimeParameters(definition) &&
             std::ranges::none_of(definition.generics, &Parameter::comptime);
    };
    auto returnType = [&](Definition definition) {
      Types types;
      for (unsigned i = 0; i < typeArguments.size(); ++i)
        types[definition.decl->generics[i].name] = parseType(typeArguments[i]);
      if (definition.decl->generator) return p.function(definition, types).result;
      return p.type(definition.decl->type, *definition.file, types);
    };
    if (callee->kind == NodeKind::Member) {
      auto source = callee->children[0];
      auto *receiver = hint(source);
      if (receiver && receiver->kind == Kind::Box && callee->text == "intoInner" &&
          n->text.empty() && n->children.size() == 1 && typeArguments.empty())
        return receiver->parts.front(); // Consumption is checked when lowering the call.
      if (receiver && (receiver->kind == Kind::Optional || receiver->kind == Kind::Result) &&
          n->text.empty() && typeArguments.empty() &&
          ((callee->text == "unwrap" && n->children.size() == 1) ||
           (callee->text == "expect" && n->children.size() == 2)))
        return receiver->parts[0];
      if (receiver) {
        auto place = source;
        while (place->kind == NodeKind::Unary && (place->text == "post?" || place->text == "post!"))
          place = place->children.front();
        const auto local = place->kind == NodeKind::Name ? findLocal(place->text) : -1;
        // These are only signature hints. Full place projection, access
        // and ownership checks still happen when the receiver is lowered.
        bool writable = local < 0 || locals[local].writable;
        if (place->kind == NodeKind::Unary && place->text == "*") {
          if (auto *handle = hint(place->children.front()); handle && handle->kind == Kind::Pointer)
            writable = !handle->readOnly;
        }
        if (receiver->kind == Kind::Reference) {
          writable = !receiver->readOnly;
          receiver = receiver->parts.front();
        }
        const bool offset = callee->text == "offset" && n->children.size() == 2 && typeArguments.empty();
        if (dotDereferencesHandle(receiver, callee->text, offset)) {
          if (receiver->kind == Kind::Pointer) writable = !receiver->readOnly;
          receiver = receiver->parts.front();
        }
        if (receiver->kind == Kind::Class || receiver->kind == Kind::Interface || receiver->kind == Kind::Generator) {
          return probeCall(p.methods(receiver, callee->text, false), receiver,
                           ValueAt{receiver, nullptr, nullptr, writable});
        }
      }
      // An associated function is resolved on its concrete class, even
      // when the class is named through a transparent alias.
      auto base = source->kind == NodeKind::Generic ? source->children.front() : source;
      auto basePath = path(base);
      if (!basePath.empty() && findLocal(basePath.substr(0, basePath.find('.'))) < 0) {
        Type *associatedType = nullptr;
        if (source == base && generics.contains(basePath)) {
          associatedType = generics.at(basePath);
        } else {
          auto defs = p.resolve(lexicalFile(), basePath, n->span);
          if (defs.size() == 1 && (defs.front().decl->kind == DeclKind::Class ||
                                   defs.front().decl->kind == DeclKind::Alias)) {
            std::vector<Ast> arguments;
            if (source != base) arguments.assign(source->children.begin() + 1, source->children.end());
            if (arguments.size() == defs.front().decl->generics.size())
              associatedType = p.named(basePath, lexicalFile(), n->span, generics, arguments, visibleConstants(), base->span);
          }
        }
        if (associatedType && associatedType->kind == Kind::Class) {
          return probeCall(p.methods(associatedType, callee->text, true), associatedType);
        }
      }
    }
    auto key = path(callee);
    auto dot = key.find('.');
    if (!key.empty() && findLocal(key.substr(0, dot)) < 0) {
      if (owner && dot == key.npos && findLocal("self") >= 0) {
        auto methods = p.methods(owner, key, false);
        if (!methods.empty()) {
          const auto &self = locals[findLocal("self")];
          const bool writable = self.type == owner ? self.writable : !self.type->readOnly;
          return probeCall(methods, owner, ValueAt{owner, nullptr, nullptr, writable});
        }
      }
      auto ds = p.resolve(lexicalFile(), key, n->span);
      Type *result = nullptr;
      for (auto def : ds) {
        const auto &candidate = *def.decl;
        if (candidate.kind != DeclKind::Function || candidate.params.size() + 1 != n->children.size())
          continue;
        // A generic or heterogeneous overload family can still supply a
        // known return type after matching these operands. Reuse ordinary
        // type-only resolution instead of leaving every outer overload tied.
        if (!canHint(candidate)) {
          if (std::ranges::all_of(ds, [](const Definition &item) { return item.decl->kind == DeclKind::Function; }))
            return probeCall(ds, nullptr);
          return nullptr;
        }
        auto *type = returnType(def);
        if (result && result != type) {
          if (std::ranges::all_of(ds, [](const Definition &item) { return item.decl->kind == DeclKind::Function; }))
            return probeCall(ds, nullptr);
          return nullptr;
        }
        result = type;
      }
      if (result) return result;
      // Use the declared target for inference, not the expression's source
      // type. Never evaluate an operand while checking an outer overload.
      if (ds.empty() && dot == key.npos && n->text.empty() && typeArguments.size() == 1 &&
          n->children.size() == 2 && argumentModeMatches(n->children[1], ParameterMode::Value)) {
        switch (explicitConversionResult(key)) {
        case ExplicitConversionResult::Value:
          return parseType(typeArguments.front());
        case ExplicitConversionResult::Checked:
          return p.aggregate(Kind::Result, {parseType(typeArguments.front())});
        case ExplicitConversionResult::None:
          break;
        }
      }
      if (typeArguments.empty() && (generics.contains(key) || key == "bool" || key == "char" || key == "usize" || key == "isize" || key == "f32" ||
          key == "f64" ||
          (key.size() > 1 && (key[0] == 'i' || key[0] == 'u') && key[1] >= '0' && key[1] <= '9'))) {
        auto *target = p.named(key, lexicalFile(), n->span, generics);
        if (n->children.size() == 2 && mathInteger(n->children[1])) return target;
      }
    }
    return nullptr;
  }
  default:
    return nullptr;
  }
}

Type *Body::branchHint(const Ast &n) {
  if (!n) return nullptr;
  auto *t = hint(n);
  if (t == p.voidTy || t == p.neverTy) return nullptr;
  return t;
}

ValueAt Body::consumedField(const Field &field, Span span) {
  auto &part = locals[consumedFields[field.index].local];
  auto id = consumedFields[field.index].local;
  if (!initialized[consumedSelf] || !initialized[id])
    fail(span, "receiver field '" + field.decl->name + "' is not initialized on every incoming path", "E230");
  indexField(span, owner, *field.decl);
  return {part.type, nullptr, part.slot, part.writable, id, true};
}

ValueAt Body::name(const Ast &n, bool useScopedCallable) {
  if (packElements(n->text)) fail(n->span, "value pack is not a value; use iteration or expansion", "E230");
  int i = findLocal(n->text);
  if (i >= 0) {
    if (locals[i].runtimeOnly)
      fail(n->span, "compile-time evaluation cannot read runtime binding '" + n->text + "'", "E220");
    if (initialized[i].mayHaveEnded())
      fail(n->span, "cannot use a binding whose lifetime has ended after drop", "E230");
    if (n->text == "self" && constructing && constructed.size() < owner->fields.size())
      fail(n->span, "self cannot escape before every field is initialized", "E230");
    if (i == consumedSelf) requireCompleteReceiver(n->span);
    const auto &l = locals[i];
    if (scopedCallableInput(l.reference) && (!useScopedCallable || deferredCleanup))
      fail(n->span, "a scoped callable parameter may only be invoked or reborrowed for an immediate call", "E230");
    indexSymbol(n->span, l.declaration);
    auto origin = bindingOrigin(i);
    if (l.reference || p.hasReference(l.type)) origin.via = i;
    return {l.type, nullptr, l.slot, l.writable, i, true, false, origin, l.noBorrowPayload};
  }
  if (defaultInitializerConstants)
    if (auto constant = defaultInitializerConstants->find(n->text);
        constant != defaultInitializerConstants->end())
      return {constant->second.first, constant->second.second};
  if (owner)
    for (const auto &f : owner->fields) {
      if (f.decl->name != n->text) continue;
      int self = findLocal("self");
      if (self < 0) break;
      if (self == consumedSelf && !consumedFields.empty()) return consumedField(f, n->span);
      if (constructing && !constructed.contains(f.index))
        fail(n->span, "field is not initialized yet", "E230");
      indexField(n->span, owner, *f.decl);
      Value *receiver = nullptr;
      if (locals[self].type == owner) {
        requireInit({owner, nullptr, locals[self].slot, true, self}, n->span);
        receiver = locals[self].slot;
      } else if (deferredCleanup)
        receiver = ir.CreateLoad(p.storage(locals[self].type), locals[self].slot);
      else
        receiver = fn->getArg(0);
      Borrow origin;
      if (f.type->kind != Kind::Pointer || f.decl->readOnly || positionContext || bindingAlias) {
        origin.root = self;
        origin.fields.push_back(f.index);
      }
      return {f.type,
              nullptr,
              ir.CreateStructGEP(owner->ir, receiver, f.index),
              !locals[self].type->readOnly && !f.decl->readOnly,
              -1,
              true,
              false,
              std::move(origin)};
    }
  auto defs = p.resolve(lexicalFile(), n->text, n->span);
  if (defs.size() == 1 && defs[0].decl->kind == DeclKind::Global) {
    if (auto *hints = p.options.editorHints; hints && hints->workspace && !defs[0].file->standard)
      indexSymbol(n->span, defs[0].decl->nameSpan, false);
    auto &g = p.global(defs[0]);
    return {g.type, nullptr, g.ir, !defs[0].decl->readOnly, -1, true};
  }
  if (!defs.empty() && std::ranges::all_of(defs, [](const Definition &definition) {
        return definition.decl->generator;
      }))
    fail(n->span, "generator factories must be called directly; function values are not supported", "E290");
  if (defs.size() == 1 && defs[0].decl->kind == DeclKind::Function && defs[0].decl->generics.empty()) {
    if (hasValuePack(*defs[0].decl)) fail(n->span, "value pack function requires a direct call", "E290");
    if (defs[0].decl->comptime || hasComptimeParameters(*defs[0].decl))
      fail(n->span, "comptime functions require a direct call");
    if (auto *hints = p.options.editorHints; hints && hints->workspace && !defs[0].file->standard &&
        !defs[0].decl->external && !defs[0].decl->exported)
      indexSymbol(n->span, defs[0].decl->nameSpan, false);
    auto &f = p.function(defs[0]);
    p.lower(f, evaluating);
    return {p.signature(f), f.cBridge ? f.cBridge : f.ir};
  }
  if (defs.size() > 1) fail(n->span, "overloaded name requires a call with arguments");
  fail(n->span, "unknown value '" + n->text + "'");
}

ValueAt Body::numeric(const Ast &n, Type *t) {
  auto number = parseNumber(n->text);
  if (!number.suffix.empty())
    t = p.named(number.suffix, lexicalFile(), n->span);
  else if (!t || (number.floating ? t->kind != Kind::Float : t->kind != Kind::Int))
    t = number.floating ? p.canonical.at("f64") : p.integer(32, true);
  if (!number.floating) {
    if (!fits(number.integer, t->bits, t->sign))
      fail(n->span, "integer literal does not fit '" + t->name + "'", "E211");
    return {t, ConstantInt::get(t->ir, number.integer.sextOrTrunc(t->bits))};
  }
  APFloat f(t->bits == 32 ? APFloat::IEEEsingle() : APFloat::IEEEdouble());
  auto status = f.convertFromString(number.decimal, APFloat::rmNearestTiesToEven);
  if (!status) {
    consumeError(status.takeError());
    fail(n->span, "invalid floating-point literal", "E211");
  }
  return {t, ConstantFP::get(p.context, f)};
}

ValueAt Body::place(const Ast &n) {
  llvm::SaveAndRestore pathGuard(writablePath, static_cast<const Node *>(n.get()));
  llvm::SaveAndRestore guard(positionContext, true);
  auto v = expression(n);
  if (v.type == p.neverTy) return v;
  if (!v.address) fail(n->span, "expected an assignable storage location");
  if (v.type->kind == Kind::Interface) fail(n->span, "an interface cannot be assigned by value");
  if (v.local >= 0 && !locals[v.local].reference && v.address == locals[v.local].slot) {
    // The destination is the slot, even when it currently holds a pointer.
    v.origin = {v.local};
  } else if (v.origin.root < 0) {
    v.origin.root = v.local;
  }
  requireSubposition(v.origin, n->span);
  trackSubposition(v.origin);
  return v;
}

ValueAt Body::dotReceiver(ValueAt value, std::string_view member, Span span, bool pointerOffset) {
  // References are legacy storage aliases, not another public pointer layer.
  if (value.type->kind == Kind::Reference) value = dereference(value, span);
  if (dotDereferencesHandle(value.type, member, pointerOffset))
    return dereference(value, span, true);
  return value;
}

ValueAt Body::member(const Ast &n) {
  auto base = n->children[0];
  auto tupleIndex = [&](Type *tuple) {
    unsigned index = 0;
    auto end = n->text.data() + n->text.size();
    auto [last, error] = std::from_chars(n->text.data(), end, index);
    if (error != std::errc{} || last != end || index >= tuple->parts.size())
      fail(n->span, "tuple field index is out of range");
    return index;
  };
  auto target = base->kind == NodeKind::Generic ? base->children[0] : base;
  auto basePath = path(target);
  if (!basePath.empty() && findLocal(basePath.substr(0, basePath.find('.'))) < 0) {
    auto defs = p.resolve(lexicalFile(), basePath, n->span);
    if (target == base && defs.size() == 1 && defs[0].decl->kind == DeclKind::Error) {
      if (auto *hints = p.options.editorHints; hints && hints->workspace && !defs[0].file->standard)
        indexSymbol(target->span, defs[0].decl->nameSpan, false);
      return {p.errorTy, ir.getInt32(p.errorCode(defs[0], n->text))};
    }
    if (defs.size() == 1 &&
        (defs[0].decl->kind == DeclKind::Enum || defs[0].decl->kind == DeclKind::Alias)) {
      std::vector<Ast> args;
      if (target != base) args.assign(base->children.begin() + 1, base->children.end());
      // Named type resolution already applies transparent aliases and
      // visibility checks. A bare variant uses its target's enum identity.
      auto *t = p.named(basePath, lexicalFile(), n->span, generics, args, visibleConstants(), target->span);
      if (t->kind != Kind::Enum) fail(n->span, "a bare type member requires an enum type", "E201");
      p.ensureSized(t, n->span);
      auto v = std::ranges::find(t->variants, n->text, &Variant::name);
      if (v == t->variants.end() || !v->fields.empty())
        fail(n->span, "expected an enum member without a payload");
      return {t, ir.CreateInsertValue(Constant::getNullValue(t->ir), ConstantInt::get(p.context, v->tag), 0),
              nullptr, false, -1, false, false, {}, t->scopedBorrow};
    }
    if (target == base && !p.import(lexicalFile(), basePath).empty()) {
      auto full = p.resolve(lexicalFile(), basePath + "." + n->text, n->span);
      if (full.size() == 1 && full[0].decl->kind == DeclKind::Global) {
        if (auto *hints = p.options.editorHints; hints && hints->workspace && !full[0].file->standard)
          indexSymbol(n->span, full[0].decl->nameSpan, false);
        auto &g = p.global(full[0]);
        return {g.type, nullptr, g.ir, !full[0].decl->readOnly, -1, true};
      }
      if (!full.empty() && std::ranges::all_of(full, [](const Definition &definition) {
            return definition.decl->generator;
          }))
        fail(n->span, "generator factories must be called directly; function values are not supported", "E290");
      if (full.size() == 1 && full[0].decl->kind == DeclKind::Function && full[0].decl->generics.empty()) {
        if (hasValuePack(*full[0].decl)) fail(n->span, "value pack function requires a direct call", "E290");
        if (full[0].decl->unsafe || full[0].decl->comptime || hasComptimeParameters(*full[0].decl))
          fail(n->span, "function requires a direct call");
        if (auto *hints = p.options.editorHints; hints && hints->workspace && !full[0].file->standard &&
            !full[0].decl->external && !full[0].decl->exported)
          indexSymbol(n->span, full[0].decl->nameSpan, false);
        auto &f = p.function(full[0]);
        p.lower(f, evaluating);
        return {p.signature(f), f.cBridge ? f.cBridge : f.ir};
      }
      fail(n->span, "unresolved imported symbol '" + basePath + "." + n->text + "'");
    }
  }
  if (!consumedFields.empty() && base->kind == NodeKind::Name && base->text == "self" &&
      findLocal("self") == consumedSelf) {
    auto field = std::ranges::find_if(owner->fields, [&](const Field &f) { return f.decl->name == n->text; });
    if (field != owner->fields.end()) return consumedField(*field, n->span);
  }
  ValueAt v;
  if (constructing && base->kind == NodeKind::Name && base->text == "self") {
    auto *receiver = locals[findLocal("self")].type;
    v = {owner, nullptr, fn->getArg(0), !receiver->readOnly, -1, true};
  } else {
    // Project through an existing wrapper payload before deciding whether
    // the selected field must be copied. The wrapper itself is not consumed.
    llvm::SaveAndRestore guard(positionContext, true);
    v = expression(base);
  }
  if (v.type == p.neverTy) return v;
  v = dotReceiver(v, n->text, n->span);
  if (v.type->kind == Kind::Pointer || v.type->kind == Kind::Box)
    fail(n->span, "no field '" + n->text + "' on this pointer or Box; only one layer is dereferenced", "E230");
  if (!v.borrowed && p.drops(v.type)) {
    // Keep the complete owner alive until the enclosing expression finishes.
    // The selected field remains a borrowed place and cannot be moved out.
    auto id = bind(" <projected temporary " + std::to_string(locals.size()) + ">",
                   v.type, false, read(v, n->span), n->span, temporaryScope);
    initialized[id].ownedAllocations = v.ownedAllocations;
    v = {v.type, nullptr, locals[id].slot, false, id, true, true, v.origin};
  }
  p.ensureSized(v.type, n->span);
  if (v.type->kind == Kind::Tuple) {
    auto index = tupleIndex(v.type);
    return payload(v, index, v.type->parts[index]);
  }
  if (v.type->kind != Kind::Class) fail(n->span, "member access requires a class instance");
  auto f = std::ranges::find_if(v.type->fields, [&](const Field &f) { return f.decl->name == n->text; });
  if (f == v.type->fields.end()) fail(n->span, "unknown field '" + n->text + "'");
  if (!f->decl->visible && owner != v.type) fail(n->span, "field '" + n->text + "' is private");
  if (constructing && base->kind == NodeKind::Name && base->text == "self" && !constructed.contains(f->index))
    fail(n->span, "field is not initialized yet", "E230");
  indexField(n->span, v.type, *f->decl);
  auto field = payload(v, f->index, f->type);
  field.writable &= !f->decl->readOnly && !v.type->scopedBorrow;
  return field;
}

Value *Body::arrayStorage(ValueAt array, Span span, std::size_t scope) {
  if (!p.hasReference(array.type)) return asPointer(array, span).value;
  checkAccess(array, false, span);
  pinBorrow(array, span, scope);
  if (array.address) return array.address;
  auto *storage = slot(array.type, "borrowed.array");
  ir.CreateStore(read(array, span), storage);
  return storage;
}

ValueAt Body::index(const Ast &n, Type *expected) {
  auto v = expression(n->children[0]);
  if (v.type == p.neverTy) return v;
  requireInit(v, n->span);
  auto *t = v.type;
  if (t->kind == Kind::Box)
    fail(n->span, "indexing a Box payload requires explicit dereference", "E230");
  if (!v.borrowed && p.drops(t))
    fail(n->span, "bind a resource-owning array before indexing or borrowing it", "E290");
  if (n->kind == NodeKind::Index && t->kind == Kind::Class) {
    p.ensureSized(t, n->span);
    auto *contract = indexContract(t, false, n->span);
    if (!contract) fail(n->span, "class indexing requires core.Indexable or core.MutableIndexable", "E230");
    const bool write = v.writable && requestsWritableIndex(n);
    if (write)
      if (auto *mut = indexContract(t, true, n->span)) contract = mut;
    const bool writable = write && indexAccess(contract->def) == IndexAccess::Write;
    auto call = std::make_shared<Node>();
    call->kind = NodeKind::Call;
    call->span = n->span;
    if (writable) call->text = "#";
    call->children = {nullptr, n->children[1]};
    const auto &methods = t->conformances.at(contract);
    auto selected = std::ranges::find_if(methods, [&](const Definition &method) {
      return method.decl->readOnly != writable;
    });
    if (selected == methods.end()) fail(n->span, "missing indexing implementation", "E230");
    auto pointer = invoke(call, {*selected}, {}, v, t);
    if (!live()) return neverValue();
    return dereference(pointer, n->span);
  }
  if (n->kind == NodeKind::Slice && isStandardVec(t)) {
    auto call = std::make_shared<Node>();
    call->kind = NodeKind::Call;
    call->span = n->span;
    call->children = {nullptr};
    // Vec slicing uses an asSlice overload. During argument
    // evaluation a reserved Vec is still readable, but cannot produce a
    // mutable slice while its receiver reservation is pending.
    if (p.options.auditBorrows && v.writable && hasReceiverReservation(v)) v.writable = false;
    v = invoke(call, p.methods(t, "asSlice", false), {}, v, t);
    t = v.type;
  }
  if (t->kind != Kind::Array && t->kind != Kind::Slice) fail(n->span, "indexing requires an array or slice");
  auto *element = t->parts[0];
  auto *zero = ConstantInt::get(p.sizeTy->ir, 0);
  Value *count, *address;
  bool writable;
  if (t->kind == Kind::Array) {
    count = ConstantInt::get(p.sizeTy->ir, t->count);
    if (n->kind == NodeKind::Slice && p.hasReference(t))
      fail(n->span, "reference-bearing arrays cannot expose a raw slice", "E230");
    address = arrayStorage(v, n->span, temporaryScope);
    writable = v.writable;
  } else {
    auto *slice = read(v, n->span);
    if (v.origin.raw) {
      requireSubposition(v.origin, n->span);
      if (v.origin.root >= 0) checkRootAccess(v.origin.root, v.origin, false, n->span);
    }
    count = ir.CreateExtractValue(slice, 1);
    address = ir.CreateExtractValue(slice, 0);
    writable = !t->readOnly;
  }
  auto bound = [&](const Ast &node, bool inclusive) -> Value * {
    auto x = expression(node);
    if (x.type == p.neverTy) return nullptr;
    if (x.type->kind != Kind::Int) fail(node->span, "array index must be an integer");
    auto *raw = read(x, node->span);
    auto *width = ir.getIntNTy(std::max(x.type->bits, p.pointerBits()));
    auto *i = ir.CreateIntCast(raw, width, x.type->sign);
    auto *length = ir.CreateZExtOrTrunc(count, width);
    Value *ok = inclusive ? ir.CreateICmpULE(i, length) : ir.CreateICmpULT(i, length);
    if (x.type->sign) ok = ir.CreateAnd(ok, ir.CreateICmpSGE(raw, ConstantInt::get(raw->getType(), 0)));
    guard(ir, ok);
    return ir.CreateZExtOrTrunc(i, p.sizeTy->ir);
  };
  auto offset = [&](Value *i) -> Value * {
    if (t->kind == Kind::Array) return ir.CreateGEP(t->ir, address, {ir.getInt32(0), i});
    return ir.CreateGEP(p.storage(element), address, i);
  };
  if (n->kind == NodeKind::Index) {
    auto *i = bound(n->children[1], false);
    if (!i) return neverValue();
    Borrow origin;
    if (t->kind == Kind::Array) {
      origin = v.origin;
      if (v.local >= 0 && v.address == locals[v.local].slot && !locals[v.local].reference &&
          !p.hasReference(v.type))
        origin = {v.local};
      auto *constant = dyn_cast<ConstantInt>(i);
      if (constant && constant->getValue().getActiveBits() <= 32 && origin.canProjectFields &&
          !origin.alternatives)
        origin.fields.push_back(static_cast<unsigned>(constant->getZExtValue()));
      else {
        // We know the enclosing array, not which element was selected.
        // Retain its generation without making future projections precise.
        if (origin.canProjectFields && !origin.alternatives && origin.root >= 0) {
          origin.fields.push_back(std::numeric_limits<unsigned>::max());
          trackSubposition(origin);
        }
        origin.canProjectFields = false;
      }
    } else if (v.origin.raw) {
      origin = v.origin;
    } else if (t->readOnly && v.origin.checkedView && v.origin.root >= 0 && !v.origin.raw) {
      // Scoped view inputs also accept ordinary slice descriptors. Their
      // parameter slots do not prove the lifetime of the storage underneath.
      auto isViewInput = [&](int root) {
        const auto &source = locals[root];
        return source.reference && source.origin.checkedView && source.origin.root == root;
      };
      if (!isViewInput(v.origin.root) &&
          (!v.origin.alternatives || std::ranges::none_of(*v.origin.alternatives, isViewInput))) {
        origin = v.origin;
        origin.checkedView = false; // The element is a regular scalar place.
      }
    }
    if (t->kind == Kind::Slice && origin.root < 0) origin.untrackedSliceElement = true;
    ValueAt item{element, nullptr, offset(i), writable, t->kind == Kind::Array ? v.local : -1,
                 true, v.temporaryBorrow, std::move(origin)};
    item.indirectPlace = v.indirectPlace;
    return item;
  }
  Value *lo = zero, *hi = count;
  if (n->children.size() > 1) {
    auto range = n->children[1];
    if (range->text != "..") fail(range->span, "slice ranges must use '..'");
    // Evaluate both endpoints before making the range check.
    auto low = expression(range->children[0]);
    if (low.type == p.neverTy) return low;
    if (low.type->kind != Kind::Int) fail(range->span, "slice bounds must be integers");
    auto *left = read(low, range->span);
    hi = bound(range->children[1], true);
    if (!hi) return neverValue();
    auto *width = ir.getIntNTy(std::max(low.type->bits, p.pointerBits()));
    auto *wide = ir.CreateIntCast(left, width, low.type->sign);
    Value *valid = ir.CreateICmpULE(wide, ir.CreateZExtOrTrunc(hi, width));
    if (low.type->sign)
      valid = ir.CreateAnd(valid, ir.CreateICmpSGE(left, ConstantInt::get(left->getType(), 0)));
    guard(ir, valid);
    lo = ir.CreateZExtOrTrunc(wide, p.sizeTy->ir);
  }
  // Form a shared view directly from the array place when returning under
  // a checked contract. An intermediate mutable slice would lose its owner.
  const bool checkedReadonly = checkedViewReturn && t->kind == Kind::Array &&
                               expected && expected->kind == Kind::Slice &&
                               p.readonlyView(expected) && expected->parts[0] == element;
  auto *slice = p.slice(element, !writable || checkedReadonly);
  auto *out = ir.CreateInsertValue(Constant::getNullValue(slice->ir), offset(lo), 0);
  auto origin = p.readonlyView(slice) ? viewOrigin(v, t->kind == Kind::Array) : Borrow{};
  if (!origin.checkedView) {
    if (t->kind == Kind::Array && v.address) {
      origin = v.origin;
      if (origin.root < 0) origin.root = v.local;
      if (origin.root >= 0) {
        if (origin.canProjectFields && !origin.alternatives) {
          // A slice is tied to the array's elements, which are replaced
          // when the enclosing array is replaced, even if its slot survives.
          constexpr auto elements = std::numeric_limits<unsigned>::max();
          origin.fields.push_back(elements);
          trackSubposition(origin);
        }
        origin.raw = true;
        origin.canProjectFields = false;
      }
    } else if (v.origin.raw) {
      origin = v.origin;
    }
  }
  return trackView({slice, ir.CreateInsertValue(out, ir.CreateSub(hi, lo), 1), nullptr, false, -1,
                    false, v.temporaryBorrow || (t->kind == Kind::Array && !v.address), origin}, n->span);
}

ValueAt Body::unary(const Ast &n, Type *expected) {
  const auto &op = n->text;
  auto *destination = localConstruction;
  const auto &operand = n->children.front();
  const bool constructing = op == "post!" && destination && destination->initializer == n.get() &&
                            operand->kind == NodeKind::Call;
  LocalConstruction callPlacement{operand.get(), constructing ? destination->expected : nullptr,
                                  nullptr, constructing ? destination->destination : nullptr, true};
  auto v = [&] {
    llvm::SaveAndRestore guard(positionContext, positionContext || op == "raw");
    llvm::SaveAndRestore access(writablePath, op == "raw" ? static_cast<const Node *>(operand.get()) : writablePath);
    llvm::SaveAndRestore construction(localConstruction, constructing ? &callPlacement : localConstruction);
    auto *context = op == "!" ? p.boolTy
                              : op == "-" ? literalNumericContext(operand, expected) : nullptr;
    return expression(operand, context);
  }();
  if (v.type == p.neverTy) return v;
  if (op == "raw") {
    const auto &target = n->children.front();
    const int local = target->kind == NodeKind::Name ? findLocal(target->text) : -1;
    const auto *reference = referenceHint(target);
    if (reference && reference->kind == Kind::Reference &&
        (local < 0 || (!locals[local].fixedAlias && !locals[local].borrowedParameter)))
      fail(n->span, "address-of a reference value requires explicit dereference; use raw *value", "E230");
    if (!v.address) fail(n->span, "address-of requires an existing storage location");
    if (generatorItem && (v.local >= 0 || v.origin.root >= 0))
      fail(n->span, "raw addresses of generator locals cannot be exported; use a short checked borrow", "E230");
    if (closure && v.writable) checkAccess(v, true, n->span);
    auto pointer = asPointer(v, n->span);
    if (v.writable && !pointer.origin.independentHeap) exposeBorrowContents(pointer.origin.root);
    trackSubposition(pointer.origin);
    return pointer;
  }
  if (op == "*") {
    return dereference(v, n->span);
  }
  if (op == "post!" || op == "post?") {
    const bool optional = op == "post?";
    auto chosen = std::ranges::find_if(propagationHandlers.rbegin(), propagationHandlers.rend(),
                                     [&](const auto *scope) { return scope->catchesErrors != optional; });
    auto *handler = chosen == propagationHandlers.rend() ? nullptr : *chosen;
    if (!handler) {
      if (deferredCleanup)
        fail(n->span, "deferred cleanup cannot propagate; handle the result or absence locally", "E231");
      if (generatorItem)
        fail(n->span, "a generator has no propagation channel; handle the result or optional explicitly", "E231");
    }
    Type *emptyChannel = nullptr;
    if (optional) {
      if (v.type->kind != Kind::Optional)
        fail(n->span, "postfix '?' requires an Optional operand, found '" + v.type->name + "'", "E201");
      if (!handler) {
        if (!result)
          fail(n->span, "postfix '?' requires an explicit or contextual Optional return type",
               evaluating ? "E220" : "E201");
        emptyChannel = result->kind == Kind::Result ? result->parts[0] : result;
        if (emptyChannel->kind != Kind::Optional) {
          if (result->kind == Kind::Result)
            fail(n->span,
                 "postfix '?' requires '?U' or '!?U'; use 'value? orelse { return LookupError.NotFound; }' to map "
                 "absence to an error",
                 "E201");
          fail(n->span, "postfix '?' requires an Optional return channel ('?U' or '!?U')", "E201");
        }
      }
      if (!(positionContext || bindingAlias) && v.borrowed && !p.copyable(v.type->parts[0]))
        fail(n->span, "cannot copy the Optional payload; use '(move value)?' to consume a movable owner",
             "E230");
    } else if ((!callPlacement.errorStatus && v.type->kind != Kind::Result) ||
               (!handler && (!result || result->kind != Kind::Result))) {
      fail(n->span, "error propagation requires a result and a fallible function");
    }
    auto *tag = callPlacement.errorStatus;
    if (!tag) tag = ir.CreateExtractValue(read(v, n->span, false), 0);
    auto *success = block("try.ok"), *failure = block(optional ? "try.null" : "try.error");
    ir.CreateCondBr(optional ? tag : ir.CreateICmpEQ(tag, ir.getInt32(0)), success, failure);
    ir.SetInsertPoint(failure);
    if (handler) {
      propagateTo(*handler, tag);
    } else if (optional) {
      auto *empty = Constant::getNullValue(emptyChannel->ir);
      emitReturn(emptyChannel == result ? ValueAt{result, empty} : wrap(result, empty, true), n->span);
    } else {
      emitReturn({p.errorTy, tag}, n->span);
    }
    ir.SetInsertPoint(success);
    if (callPlacement.errorStatus) {
      destination->address = callPlacement.address;
      return v;
    }
    auto out = payload(v, 1, v.type->parts[0]);
    if ((positionContext || bindingAlias) && out.address) {
      if (out.origin.canProjectFields && !out.origin.alternatives) out.origin.fields.push_back(1);
      return out;
    }
    return {out.type, read(out, n->span), nullptr, false, -1, false, out.temporaryBorrow, out.origin};
  }
  auto *raw = read(v, n->span);
  if (op == "!") return {p.boolTy, ir.CreateNot(raw)};
  if (v.type->kind == Kind::Float && op == "-") return {v.type, ir.CreateFNeg(raw)};
  if (v.type->kind != Kind::Int) fail(n->span, "integer operand required for '" + op + "'");
  auto *t = v.type;
  if (op == "~") return {t, ir.CreateNot(raw)};
  return {t, checkedNumber("-", ConstantInt::get(t->ir, 0), raw, t->sign, t->sign)};
}

Value *Body::checkedNumber(std::string_view op, Value *a, Value *b, bool sign, bool rightSign) {
  if (evaluating || p.options.profile != "hosted") return binaryNumber(ir, op, a, b, sign, rightSign);
  return binaryNumber(ir, op, a, b, sign, rightSign, [&](NumericTrap reason) {
    StringRef message;
    switch (reason) {
    case NumericTrap::IntegerOverflow: message = "VAQRIN_TRAP:IntegerOverflow\n"; break;
    case NumericTrap::DivisionByZero: message = "VAQRIN_TRAP:DivisionByZero\n"; break;
    case NumericTrap::InvalidShift: message = "VAQRIN_TRAP:InvalidShift\n"; break;
    }
    // The report lives only in the failing block; the same LLVM trap remains
    // the terminal operation, with no stack unwinding or behavior on success.
    auto *ptr = PointerType::getUnqual(p.context);
    auto puts = p.module->getOrInsertFunction("fputs", FunctionType::get(ir.getInt32Ty(), {ptr, ptr}, false));
    auto flush = p.module->getOrInsertFunction("fflush", FunctionType::get(ir.getInt32Ty(), {ptr}, false));
    auto *stream = p.standardStream(ir, true);
    ir.CreateCall(puts, {p.bytes(message.str()), stream});
    ir.CreateCall(flush, {stream});
  });
}

ValueAt Body::operate(std::string_view op, ValueAt a, ValueAt b, Span span) {
  if (a.type == p.neverTy) return a;
  if (b.type == p.neverTy) return b;
  if (a.type == p.boolTy || a.type == p.charTy || a.type == p.errorTy || a.type->kind == Kind::Pointer) {
    if (a.type != b.type || (op != "==" && op != "!="))
      fail(span, "incompatible operands for '" + std::string(op) + "'");
    if (a.type->kind == Kind::Pointer && !a.type->ir->isPointerTy()) {
      auto *left = read(a, span), *right = read(b, span);
      auto *same = ir.CreateAnd(ir.CreateICmpEQ(ir.CreateExtractValue(left, 0), ir.CreateExtractValue(right, 0)),
                                ir.CreateICmpEQ(ir.CreateExtractValue(left, 1), ir.CreateExtractValue(right, 1)));
      return {p.boolTy, op == "==" ? same : ir.CreateNot(same)};
    }
    return {p.boolTy, binaryNumber(ir, op, read(a, span), read(b, span), false, false)};
  }
  if (a.type->kind == Kind::Enum && a.type == b.type &&
      std::ranges::all_of(a.type->variants, [](const auto &v) { return v.fields.empty(); })) {
    if (op != "==" && op != "!=") fail(span, "enum values support only equality comparison");
    return {p.boolTy,
            binaryNumber(ir, op, read(payload(a, 0, p.integer(a.type->bits, a.type->sign)), span),
                         read(payload(b, 0, p.integer(b.type->bits, b.type->sign)), span), false, false)};
  }
  bool shift = op.starts_with("<<") || op == ">>";
  auto *at = a.type, *bt = b.type;
  auto *av = read(a, span), *bv = read(b, span);
  if ((shift && (at->kind != Kind::Int || bt->kind != Kind::Int)) || (!shift && at != bt) ||
      (at->kind != Kind::Int && at->kind != Kind::Float))
    fail(span,
         "incompatible operands '" + at->name + "' and '" + bt->name + "' for '" + std::string(op) + "'");
  auto *r = checkedNumber(op, av, bv, at->sign, bt->sign);
  if (!r) fail(span, "operator '" + std::string(op) + "' is unavailable for '" + at->name + "'");
  bool compare = op == "==" || op == "!=" || op == "<" || op == "<=" || op == ">" || op == ">=";
  return {compare ? p.boolTy : at, r};
}

ValueAt Body::compareText(const Ast &n, ValueAt left) {
  // Keep each owning operand alive until after both operands have been evaluated.
  enter();
  auto view = [&](ValueAt value, const std::string &name) -> Value * {
    if (value.type != p.viewTy && value.type != p.textTy)
      fail(n->span, "text equality requires two text operands");
    if (p.drops(value.type)) {
      int owner = bind(name, value.type, false, read(value, n->span), n->span);
      value = {value.type, nullptr, locals[owner].slot, false, owner, true};
    }
    return textView(value, n->span);
  };
  auto *a = view(left, " <text left>");
  auto right = expression(n->children[1]);
  if (!live()) {
    leave();
    return neverValue();
  }
  auto *b = view(right, " <text right>");
  auto *aLength = ir.CreateExtractValue(a, 1);
  auto *bLength = ir.CreateExtractValue(b, 1);
  auto *aData = ir.CreateExtractValue(a, 0);
  auto *bData = ir.CreateExtractValue(b, 0);
  auto *from = ir.GetInsertBlock();
  auto *header = block("text.compare"), *bytes = block("text.bytes"), *advance = block("text.advance"),
       *end = block("text.compared");
  ir.CreateCondBr(ir.CreateICmpEQ(aLength, bLength), header, end);
  ir.SetInsertPoint(header);
  auto *index = ir.CreatePHI(p.sizeTy->ir, 2);
  index->addIncoming(ConstantInt::get(p.sizeTy->ir, 0), from);
  ir.CreateCondBr(ir.CreateICmpEQ(index, aLength), end, bytes);
  ir.SetInsertPoint(bytes);
  auto *byte = ir.getInt8Ty();
  auto *aByte = ir.CreateLoad(byte, ir.CreateGEP(byte, aData, index));
  auto *bByte = ir.CreateLoad(byte, ir.CreateGEP(byte, bData, index));
  ir.CreateCondBr(ir.CreateICmpEQ(aByte, bByte), advance, end);
  ir.SetInsertPoint(advance);
  index->addIncoming(ir.CreateAdd(index, ConstantInt::get(p.sizeTy->ir, 1)), advance);
  ir.CreateBr(header);
  ir.SetInsertPoint(end);
  auto *same = ir.CreatePHI(ir.getInt1Ty(), 3);
  same->addIncoming(ir.getFalse(), from);
  same->addIncoming(ir.getTrue(), header);
  same->addIncoming(ir.getFalse(), bytes);
  Value *result = n->text == "==" ? static_cast<Value *>(same) : ir.CreateNot(same);
  leave();
  return {p.boolTy, result};
}

ValueAt Body::keepOperatorOperand(ValueAt value, Span span) {
  if (value.borrowed) return value;
  // Own the evaluated temporary until the enclosing full expression ends,
  // also when a later operand propagates or a comparison short-circuits.
  auto *existing = value.constructedInPlace ? value.address : nullptr;
  auto *initial = existing ? nullptr : read(value, span);
  auto id = bind(" <operator operand " + std::to_string(locals.size()) + ">", value.type, false,
                 initial, span, temporaryScope, existing);
  recordBorrow(id, value, span);
  initialized[id].ownedAllocations = value.ownedAllocations;
  return {value.type, nullptr, locals[id].slot, false, id, true, true, bindingOrigin(id)};
}

static bool usesOperatorOverload(Type *type) {
  return type->kind == Kind::Class || type->kind == Kind::Interface;
}

ValueAt Body::overloadOperator(std::string_view op, ValueAt left, const Ast &right, Span span,
                              ValueAt *comparisonMiddle) {
  auto defs = p.methods(left.type, "operator" + std::string(op), false);
  if (defs.empty()) fail(span, "type does not implement '" + std::string(op) + "'");
  if (!left.borrowed) left = keepOperatorOperand(left, span);
  auto call = std::make_shared<Node>();
  call->kind = NodeKind::Binary;
  call->span = span;
  call->text = op;
  call->children = {nullptr, right};
  auto value = invoke(call, defs, {}, left, left.type, false, nullptr, false, comparisonMiddle);
  if (value.type != p.neverTy && value.type != p.boolTy &&
      (op == "==" || op == "!=" || op == "<" || op == "<=" || op == ">" || op == ">="))
    fail(span, "comparison operator must return bool", "E201");
  return value;
}

ValueAt Body::binary(const Ast &n, Type *expected) {
  auto &op = n->text;
  if (op == "catch" || op == "orelse") return fallback(n, expected);
  if (op == ".." || op == "..=")
    fail(n->span, "range values are currently supported in for and slicing", "E290");
  if (op == "&&" || op == "||") {
    auto a = expression(n->children[0], p.boolTy);
    if (a.type == p.neverTy) return a;
    auto *v = read(a, n->span);
    auto *from = ir.GetInsertBlock(), *rhs = block("logic.rhs"), *end = block("logic.end");
    auto initial = initialized;
    ir.CreateCondBr(v, op == "&&" ? rhs : end, op == "&&" ? end : rhs);
    ir.SetInsertPoint(rhs);
    auto b = expression(n->children[1], p.boolTy);
    Value *right = nullptr;
    BasicBlock *rightBlock = nullptr;
    if (live()) {
      right = read(b, n->span);
      rightBlock = ir.GetInsertBlock();
      ir.CreateBr(end);
    }
    ir.SetInsertPoint(end);
    auto *phi = ir.CreatePHI(p.boolTy->ir, 2);
    phi->addIncoming(ir.getInt1(op == "||"), from);
    if (right) phi->addIncoming(right, rightBlock);
    merge(right ? std::vector{initial, initialized} : std::vector<BindingStates>{initial},
          initial.size());
    return {p.boolTy, phi};
  }
  bool shift = op.starts_with("<<") || op == ">>";
  if (op == "==" || op == "!=") {
    bool leftNull = n->children[0]->kind == NodeKind::Null;
    bool rightNull = n->children[1]->kind == NodeKind::Null;
    if (leftNull != rightNull) {
      auto operand = expression(n->children[leftNull ? 1 : 0]);
      if (!live()) return neverValue();
      if (operand.type->kind != Kind::Optional) fail(n->span, "null comparison requires an optional value");
      auto *tag = read(payload(operand, 0, p.boolTy), n->span, false);
      disposeTemporary(operand, n->span);
      return {p.boolTy, op == "==" ? ir.CreateNot(tag) : tag};
    }
  }
  auto *rightHint = hint(n->children[1]);
  auto *context = shift ? expected : rightHint;
  if (!shift && !rightHint && expected && expected->kind == Kind::Float)
    context = expected;
  auto left = expression(n->children[0], literalNumericContext(n->children[0], context));
  if (left.type == p.neverTy) return left;
  if (usesOperatorOverload(left.type))
    return overloadOperator(op, left, n->children[1], n->span);
  if ((left.type == p.textTy || left.type == p.viewTy) && (op == "==" || op == "!="))
    return compareText(n, left);
  left = {left.type, read(left, n->span, false)};
  auto right =
      expression(n->children[1], shift ? nullptr : literalNumericContext(n->children[1], left.type));
  if (right.type == p.neverTy) return right;
  return operate(op, left, right, n->span);
}

ValueAt Body::chain(const Ast &n) {
  // A single ordered comparison is a binary operator, including its normal
  // overload and argument rules. Only actual chains need shared operands.
  if (n->names.size() == 1) {
    auto comparison = std::make_shared<Node>(*n);
    comparison->kind = NodeKind::Binary;
    comparison->text = n->names.front();
    return binary(comparison, p.boolTy);
  }
  auto first = n->children[0];
  Type *context = nullptr;
  const bool integer = bool(mathInteger(first));
  if (integer || contextualFloat(first)) {
    for (const auto &operand : llvm::ArrayRef(n->children).drop_front()) {
      if (integer ? bool(mathInteger(operand)) : contextualFloat(operand)) continue;
      context = literalNumericContext(first, hint(operand));
      break;
    }
  }
  auto left = expression(first, context);
  if (left.type == p.neverTy) return left;
  auto *end = block("compare.end");
  std::vector<std::pair<Value *, BasicBlock *>> edges;
  std::vector<BindingStates> states;
  auto size = initialized.size();
  for (std::size_t i = 0; i < n->names.size(); ++i) {
    const auto &next = n->children[i + 1];
    const auto op = n->bindingSpans[i];
    const bool final = i + 1 == n->names.size();
    ValueAt right, v;
    if (usesOperatorOverload(left.type)) {
      v = overloadOperator(n->names[i], left, next, op, final ? nullptr : &right);
      if (v.type == p.neverTy || !live()) break;
    } else {
      left = {left.type, read(left, op, false)};
      right = expression(next, literalNumericContext(next, left.type));
      if (right.type == p.neverTy) break;
      right = {right.type, read(right, op, false)};
      v = operate(n->names[i], left, right, op);
    }
    auto *from = ir.GetInsertBlock();
    states.push_back(initialized);
    if (final) {
      edges.emplace_back(v.value, from);
      ir.CreateBr(end);
    } else {
      auto *continuation = block("compare.next");
      edges.emplace_back(ir.getFalse(), from);
      ir.CreateCondBr(v.value, continuation, end);
      ir.SetInsertPoint(continuation);
    }
    left = right;
  }
  ir.SetInsertPoint(end);
  if (edges.empty()) {
    ir.CreateUnreachable();
    return neverValue();
  }
  merge(states, size);
  auto *phi = ir.CreatePHI(p.boolTy->ir, edges.size());
  for (auto [v, b] : edges)
    phi->addIncoming(v, b);
  return {p.boolTy, phi};
}

void Body::propagateTo(PropagationHandler &handler, Value *error) {
  // Cleanup changes allocation liveness only on the signal edge.
  llvm::SaveAndRestore successState(initialized);
  clean(handler.depth);
  if (handler.error) handler.error->addIncoming(error, ir.GetInsertBlock());
  handler.states.push_back(initialized);
  ir.CreateBr(handler.target);
}

static bool reachesHandler(BasicBlock *entry, BasicBlock *handler) {
  SmallVector<BasicBlock *> pending{entry};
  SmallPtrSet<BasicBlock *, 16> visited;
  while (!pending.empty()) {
    auto *block = pending.pop_back_val();
    if (block == handler) return true;
    if (!visited.insert(block).second) continue;
    auto *terminator = block->getTerminator();
    if (!terminator) continue;
    if (auto *branch = dyn_cast<BranchInst>(terminator); branch && branch->isConditional()) {
      if (auto *condition = dyn_cast<ConstantInt>(branch->getCondition())) {
        pending.push_back(branch->getSuccessor(condition->isZero() ? 1 : 0));
        continue;
      }
    }
    llvm::append_range(pending, successors(block));
  }
  return false;
}

static bool routesSignal(const Ast &syntax, bool errors) {
  if (!syntax || syntax->kind == NodeKind::Lambda) return false;
  if (syntax->kind == NodeKind::Defer && syntax->children.front()->kind == NodeKind::Block) return false;
  if (syntax->kind == NodeKind::Unary && syntax->text == (errors ? "post!" : "post?")) return true;
  if (syntax->kind == NodeKind::Binary && syntax->text == (errors ? "catch" : "orelse"))
    return routesSignal(syntax->children[1], errors);
  return std::ranges::any_of(syntax->children, [&](const auto &node) { return routesSignal(node, errors); }) ||
         routesSignal(syntax->tail, errors);
}

ValueAt Body::fallback(const Ast &n, Type *expected) {
  const bool caught = n->text == "catch";
  const auto &alternative = n->children[1];
  if (deferredCleanup && caught && alternative->kind == NodeKind::Block &&
      alternative->children.empty() && !alternative->tail)
    fail(alternative->span, "deferred cleanup must explicitly handle errors; empty catch discards them", "E231");

  const auto initial = initialized;
  auto *other = block("fallback.other");
  PropagationHandler handler{caught, scopes.size(), other, nullptr, {}};
  if (caught) {
    IRBuilder<> destination(other);
    handler.error = destination.CreatePHI(p.errorTy->ir, 2, "fallback.error");
  }
  auto *leftEntry = ir.GetInsertBlock();
  auto *destination = localConstruction;
  const auto &left = n->children.front();
  auto *sharedSlot = branchDestination(n, expected);
  const bool canConstruct = caught && destination && destination->initializer == n.get() &&
                            left->kind == NodeKind::Unary && left->text == "post!";
  LocalConstruction leftPlacement{left.get(), canConstruct ? destination->expected : nullptr,
                                  nullptr, canConstruct ? destination->destination : nullptr};
  propagationHandlers.push_back(&handler);
  auto normal = [&] {
    if (sharedSlot) return branchValue(left, expected, sharedSlot);
    llvm::SaveAndRestore target(localConstruction, canConstruct ? &leftPlacement : localConstruction);
    return expression(left);
  }();
  propagationHandlers.pop_back();
  auto *finalAddress = sharedSlot ? sharedSlot : leftPlacement.address;
  if (!routesSignal(n->children.front(), caught))
    fail(n->span, "'" + n->text + "' requires a matching postfix propagation on the left", "E231");

  const bool runtimeFallback = !handler.states.empty() && reachesHandler(leftEntry, other);

  auto *end = block("fallback.end");
  std::vector<BindingStates> states;
  std::vector<std::pair<Value *, BasicBlock *>> edges;
  Borrow origin{};
  bool borrowPayload = false;
  bool temporaryBorrow = false;
  auto complete = [&](ValueAt value, bool cleanAlternative) {
    if (!live()) return;
    if (finalAddress) {
      if (!value.constructedInPlace || value.address != finalAddress)
        fail(n->span, "immovable catch paths must construct in the same final slot", "E290");
      if (edges.empty()) {
        origin = storedBorrow(value);
      } else if (origin != storedBorrow(value) || normal.ownedAllocations != value.ownedAllocations) {
        fail(n->span, "immovable catch paths have incompatible tracked ownership or address origins", "E290");
      }
    } else if (value.type->kind == Kind::Pointer || isFixedAddressAggregate(value.type) || p.hasReference(value.type) ||
               isDirectOrWrappedStorageView(value.type)) {
      mergeValueBorrow(origin, borrowPayload, value, n->span);
    } else if (edges.empty()) {
      origin = value.origin;
    } else if (!(origin == value.origin)) {
      origin = {};
    }
    temporaryBorrow |= value.temporaryBorrow;
    auto *data = finalAddress ? nullptr : read(value, n->span);
    if (cleanAlternative) leave();
    edges.emplace_back(data, ir.GetInsertBlock());
    states.push_back(initialized);
    ir.CreateBr(end);
  };

  auto *type = live() ? normal.type : expected;
  complete(normal, false);
  ir.SetInsertPoint(other);
  if (handler.states.empty()) {
    initialized = initial;
    initialized.resize(locals.size(), false);
  } else {
    merge(handler.states, initial.size());
  }
  enter();
  if (!n->names.empty()) {
    auto id = bind(n->names[0], p.errorTy, false, handler.error, n->span);
    indexLocal(id, n->bindingSpans[0]);
  }
  auto fallback = [&] {
    if (!finalAddress) return expression(alternative, type);
    if (alternative->kind == NodeKind::Block && alternative->text != "{}")
      return sequence(alternative, type, true, false, finalAddress);
    LocalConstruction placement{alternative.get(), type, nullptr, finalAddress};
    llvm::SaveAndRestore target(localConstruction, &placement);
    return expression(alternative, type);
  }();
  if (live()) {
    if (finalAddress && (!fallback.constructedInPlace || fallback.address != finalAddress))
      fail(alternative->span, "immovable catch alternative must construct in the final slot", "E290");
    if (!type) type = fallback.type;
    if (runtimeFallback) {
      complete(fallback, true);
    } else {
      leave();
      ir.CreateUnreachable();
    }
  } else {
    leave();
  }
  ir.SetInsertPoint(end);
  if (edges.empty()) {
    ir.CreateUnreachable();
    return neverValue();
  }
  merge(states, initial.size());
  if (type == p.voidTy) return voidValue();
  if (finalAddress) {
    destination->address = finalAddress;
    ValueAt out{type, nullptr, finalAddress, false, -1, false, temporaryBorrow, origin};
    out.constructedInPlace = true;
    out.ownedAllocations = normal.ownedAllocations;
    return out;
  }
  auto *phi = ir.CreatePHI(p.storage(type), edges.size());
  for (auto [data, block] : edges) phi->addIncoming(data, block);
  return trackView({type, phi, nullptr, false, -1, false, temporaryBorrow, origin,
                    (p.hasReference(type) || p.wrappedReadonlyView(type)) && !borrowPayload}, n->span);
}

ValueAt Body::castNumber(Type *to, const Ast &arg, Span span) {
  if (to->kind == Kind::Int && mathInteger(arg)) return expression(arg, to);
  auto v = expression(arg, to->kind == Kind::Float && arg->kind == NodeKind::Number &&
                                   parseNumber(arg->text).floating && parseNumber(arg->text).suffix.empty()
                               ? to
                               : nullptr);
  if (v.type == p.neverTy || v.type == to) return v;
  auto *from = v.type;
  if (from->kind == Kind::Enum && to->kind == Kind::Int &&
      std::ranges::all_of(from->variants, [](const auto &a) { return a.fields.empty(); })) {
    v = payload(v, 0, p.integer(from->bits, from->sign));
    from = v.type;
  }
  auto *raw = read(v, span);
  if (to->kind == Kind::Float) {
    if (from->kind == Kind::Float) return {to, ir.CreateFPCast(raw, to->ir)};
    if (from->kind == Kind::Int)
      return {to, from->sign ? ir.CreateSIToFP(raw, to->ir) : ir.CreateUIToFP(raw, to->ir)};
  }
  if (to->kind != Kind::Int || from->kind != Kind::Int) fail(span, "invalid explicit conversion");
  auto *converted = ir.CreateIntCast(raw, to->ir, from->sign);
  bool total = to->sign == from->sign ? to->bits >= from->bits : to->sign && to->bits > from->bits;
  if (total) return {to, converted};
  auto *result = p.aggregate(Kind::Result, {to});
  unsigned bits = std::max(to->bits, from->bits) + 1;
  auto *wide = ir.getIntNTy(bits);
  auto *rawWide = ir.CreateIntCast(raw, wide, from->sign);
  auto *back = ir.CreateIntCast(converted, wide, to->sign);
  auto *ok = ir.CreateICmpEQ(rawWide, back);
  if (auto *valid = dyn_cast<ConstantInt>(ok); valid && valid->isZero())
    fail(span, "statically known conversion is out of range", "E211");
  return {result, ir.CreateSelect(ok, wrap(result, converted, true).value,
                                  wrap(result, ir.getInt32(0xfffffffe), false).value)};
}

static void requireNoBuiltinTypeArguments(const Ast &n, const std::vector<Ast> &types) {
  if (!types.empty()) fail(n->span, "non-generic intrinsic does not accept type arguments", "E202");
}

ValueAt Body::builtin(std::string_view key, const Ast &n, const std::vector<Ast> &types, Type *expected) {
  auto arity = [&](unsigned count, ParameterMode mode = ParameterMode::Value) {
    if (n->children.size() != count + 1) fail(n->span, "wrong number of arguments to " + std::string(key));
    for (const auto &argument : ArrayRef<Ast>(n->children).drop_front())
      if (!argumentModeMatches(argument, mode)) rejectArgumentMode(argument);
  };
  auto unsafe = [&] {
    if (!unsafeDepth) fail(n->span, "call to '" + std::string(key) + "' requires an unsafe block", "E240");
    if (evaluating) fail(n->span, "unsafe built-in is unavailable during compile-time evaluation", "E220");
  };
  auto evaluationType = [&] {
    if (types.size() != 1) fail(n->span, "expected one type argument");
    return parseType(types[0]);
  };
  if (key == "some" || key == "ok") {
    requireNoBuiltinTypeArguments(n, types);
    arity(1);
    auto kind = key == "some" ? Kind::Optional : Kind::Result;
    auto *target = expected;
    while (target && target->kind != kind && (target->kind == Kind::Result || target->kind == Kind::Optional))
      target = target->parts[0];
    auto value = expression(n->children[1], target && target->kind == kind ? target->parts[0] : nullptr);
    if (!live()) return neverValue();
    auto *wrappedType = p.aggregate(kind, {value.type});
    if (!p.wrappedReadonlyView(wrappedType)) rejectViewEscape(value, n->span);
    auto wrapped = wrap(wrappedType, read(value, n->span), true);
    wrapped.temporaryBorrow = value.temporaryBorrow;
    wrapped.origin = value.origin;
    wrapped.noPayload = value.noPayload;
    return wrapped;
  }
  if (key == "bitCast") {
    arity(1);
    auto *to = evaluationType();
    auto value = expression(n->children[1]);
    if (!live()) return neverValue();
    auto admissible = [&](Type *t) {
      return (t->kind == Kind::Float || t->kind == Kind::Int) && t->bits % 8 == 0 &&
             p.module->getDataLayout().getTypeAllocSize(t->ir).getFixedValue() * 8 == t->bits;
    };
    if (!admissible(to) || !admissible(value.type) || to->bits != value.type->bits)
      fail(n->span, "bitCast requires padding-free integer or float types with equal widths");
    return {to, ir.CreateBitCast(read(value, n->span), to->ir)};
  }
  if (key == "ptrFromInt" || key == "ptrCast" || key == "constCast") {
    arity(1);
    unsafe();
    auto *to = evaluationType();
    if (to->kind != Kind::Pointer || !to->ir->isPointerTy())
      fail(n->span, "intrinsic requires an ordinary pointer type");
    auto v =
        expression(n->children[1], key == "ptrFromInt" && mathInteger(n->children[1]) ? p.sizeTy : nullptr);
    if (!live()) return neverValue();
    auto *raw = read(v, n->span);
    if (key == "ptrFromInt") {
      if (v.type->kind != Kind::Int) fail(n->span, "ptrFromInt requires an integer address");
      auto *addr = ir.CreateIntCast(raw, p.sizeTy->ir, v.type->sign);
      auto *valid = ir.CreateICmpNE(addr, ConstantInt::get(p.sizeTy->ir, 0));
      if (v.type->bits > p.pointerBits())
        valid = ir.CreateAnd(valid, ir.CreateICmpEQ(raw, ir.CreateZExt(addr, raw->getType())));
      if (v.type->sign)
        valid = ir.CreateAnd(valid, ir.CreateICmpSGE(raw, ConstantInt::get(raw->getType(), 0)));
      if (auto *c = dyn_cast<ConstantInt>(valid); c && c->isZero())
        fail(n->span, "invalid nonempty target address");
      guard(ir, valid);
      return {to, ir.CreateIntToPtr(addr, to->ir)};
    }
    if (v.type->kind != Kind::Pointer || !v.type->ir->isPointerTy() || (key == "ptrCast" && v.type->readOnly && !to->readOnly) ||
        (key == "constCast" && v.type->parts != to->parts))
      fail(n->span, "invalid pointer conversion or permission change");
    return {to, raw};
  }
  if (key == "volatileLoad" || key == "volatileStore") {
    bool write = key == "volatileStore";
    arity(write ? 2 : 1);
    unsafe();
    auto address = expression(n->children[1]);
    if (!live()) return neverValue();
    if (address.type->kind != Kind::Pointer || (write && address.type->readOnly))
      fail(n->span, "volatile access requires a suitably qualified pointer");
    auto *t = address.type->parts[0];
    unsigned maxWidth = p.targetTriple().isThumb() ? 32 : 64;
    if ((t->kind != Kind::Int && t->kind != Kind::Float) ||
        !(t->bits == 8 || t->bits == 16 || t->bits == 32 || t->bits == 64) || t->bits > maxWidth)
      fail(n->span, "target does not support volatile access at this width");
    auto *ptr = read(address, n->span);
    if (!write) return {t, ir.CreateLoad(t->ir, ptr, true)};
    auto v = expression(n->children[2], t);
    if (!live()) return neverValue();
    ir.CreateStore(read(v, n->span), ptr, true);
    return voidValue();
  }
  if (key == "truncToInt" || key == "roundToInt" || key == "floorToInt" || key == "ceilToInt") {
    arity(1);
    auto *to = evaluationType();
    auto v = expression(n->children[1]);
    if (!live()) return neverValue();
    if (to->kind != Kind::Int || v.type->kind != Kind::Float)
      fail(n->span, "expected a float and integer target type");
    auto *raw = read(v, n->span);
    auto intr = key == "truncToInt" ? Intrinsic::trunc : key == "floorToInt" ? Intrinsic::floor :
                key == "ceilToInt" ? Intrinsic::ceil : Intrinsic::roundeven;
    auto *rounded =
        ir.CreateCall(Intrinsic::getOrInsertDeclaration(p.module.get(), intr, {v.type->ir}), {raw});
    auto bounds = [&](bool lower) -> Constant * {
      const auto &format = v.type->bits == 32 ? APFloat::IEEEsingle() : APFloat::IEEEdouble();
      APFloat f(format);
      auto n = APInt::getOneBitSet(to->bits + 2, to->sign ? to->bits - 1 : to->bits);
      if (lower) n = to->sign ? -n : APInt(n.getBitWidth(), 0);
      f.convertFromAPInt(n, true, APFloat::rmNearestTiesToEven);
      return ConstantFP::get(p.context, f);
    };
    auto *valid =
        ir.CreateAnd(ir.CreateFCmpOGE(rounded, bounds(true)), ir.CreateFCmpOLT(rounded, bounds(false)));
    auto *safe = ir.CreateSelect(valid, rounded, ConstantFP::get(v.type->ir, 0.0));
    auto *converted = to->sign ? ir.CreateFPToSI(safe, to->ir) : ir.CreateFPToUI(safe, to->ir);
    auto *t = p.aggregate(Kind::Result, {to});
    return {t, ir.CreateSelect(valid, wrap(t, converted, true).value,
                               wrap(t, ir.getInt32(0xfffffffe), false).value)};
  }
  if (key == "panic" || key == "io.println") {
    const bool panic = key == "panic";
    if (panic) requireNoBuiltinTypeArguments(n, types);
    else if (types.size() > 1) fail(n->span, "io.println accepts at most one type argument", "E202");
    arity(1, panic ? ParameterMode::Value : ParameterMode::In);
    if (evaluating) fail(n->span, "host I/O is unavailable during compile-time evaluation", "E220");
    if (!panic && p.options.profile != "hosted")
      fail(n->span, "io.println requires the hosted profile", "E290");
    auto *target = types.empty() ? nullptr : parseType(types.front());
    if (target && !p.displayable(target))
      fail(n->span, "io.println type argument does not satisfy Display", "E230");
    auto v = expression(argumentExpression(n->children[1]), target);
    if (!live()) return neverValue();
    if (panic && v.type != p.textTy && v.type != p.viewTy)
      fail(n->span, "panic requires a text message");
    if (!panic && !p.displayable(v.type))
      fail(n->span, "io.println requires Display (text, bool, floats and integers up to 64 bits)", "E230");
    auto *value = read(v, n->span, false);
    Value *success = ir.getTrue();
    if (p.options.profile == "hosted") {
      auto *ptr = PointerType::getUnqual(p.context);
      auto *file = p.standardStream(ir, panic);
      if (v.type == p.textTy || v.type == p.viewTy) {
        auto write = p.module->getOrInsertFunction(
            "fwrite", FunctionType::get(p.sizeTy->ir, {ptr, p.sizeTy->ir, p.sizeTy->ir, ptr}, false));
        auto newline = p.module->getOrInsertFunction(
            "fputc", FunctionType::get(ir.getInt32Ty(), {ir.getInt32Ty(), ptr}, false));
        auto *len = ir.CreateExtractValue(value, 1);
        auto *written = ir.CreateCall(
            write, {ir.CreateExtractValue(value, 0), ConstantInt::get(p.sizeTy->ir, 1), len, file});
        auto *end = ir.CreateCall(newline, {ir.getInt32(10), file});
        success = ir.CreateAnd(ir.CreateICmpEQ(written, len), ir.CreateICmpSGE(end, ir.getInt32(0)));
      } else {
        std::string format;
        if (v.type->kind == Kind::Int && v.type->bits <= 64) {
          format = v.type->sign ? "%lld\n" : "%llu\n";
          value = ir.CreateIntCast(value, ir.getInt64Ty(), v.type->sign);
        } else if (v.type->kind == Kind::Float) {
          format = "%g\n";
          if (v.type->bits == 32) value = ir.CreateFPExt(value, ir.getDoubleTy());
        } else if (v.type == p.boolTy) {
          format = "%s\n";
          value = ir.CreateSelect(value, p.bytes("true"), p.bytes("false"));
        } else
          fail(n->span, "io.println supports text, bool, floats and integers up to 64 bits");
        auto print = p.module->getOrInsertFunction("printf", FunctionType::get(ir.getInt32Ty(), {ptr}, true));
        success = ir.CreateICmpSGE(ir.CreateCall(print, {p.bytes(format), value}), ir.getInt32(0));
      }
      auto flush = p.module->getOrInsertFunction("fflush", FunctionType::get(ir.getInt32Ty(), {ptr}, false));
      success = ir.CreateAnd(success, ir.CreateICmpEQ(ir.CreateCall(flush, {file}), ir.getInt32(0)));
    }
    if (panic) {
      ir.CreateCall(Intrinsic::getOrInsertDeclaration(p.module.get(), Intrinsic::trap));
      ir.CreateUnreachable();
      return neverValue();
    }
    disposeTemporary(v, n->span);
    auto *result = p.aggregate(Kind::Result, {p.voidTy});
    return {result, ir.CreateSelect(success, wrap(result, voidValue().value, true).value,
                                    wrap(result, ir.getInt32(0xfffffffd), false).value)};
  }
  fail(n->span, "unknown built-in '" + std::string(key) + "'");
}

static void rejectWritableMarker(const Ast &n) {
  if (n->text == "#") fail(n->span, "'#' requires a writable receiver", "E230");
}

[[noreturn]] static void requireWritableMarker(const Ast &n) {
  const auto &callee = n->children.front();
  const auto insertion = callee->kind == NodeKind::Generic ? callee->span : n->span;
  fail(insertion, "writable receiver call must be marked '#'", "E230");
}

// Deduce data and comptime arguments without evaluating runtime values.
// The same pattern solver is used by functions and class constructors.
bool Body::inferCallArguments(const Ast &n, Definition def,
                              const std::set<std::string> &typeNames,
                              const std::set<std::string> &valueNames,
                              Types &subst, Constants &inferredValues,
                              std::optional<std::size_t> *packArity) {
  const auto &d = *def.decl;
  bool consistent = true;
  // Probe arity through the same alias, wrapper and tuple traversal as
  // element deduction. Every occurrence denotes the same trailing pack.
  auto recordPack = [&](const Ast &pattern, std::size_t size) {
    if (!packArity || pattern->children.empty() ||
        pattern->children.back()->kind != NodeKind::PackExpansion) return false;
    const auto prefix = pattern->children.size() - 1;
    if (size < prefix || (*packArity && **packArity != size - prefix))
      consistent = false;
    else
      *packArity = size - prefix;
    return true;
  };
  struct AliasPattern {
    const Definition &definition;
    const std::vector<Ast> &arguments;
    const AliasPattern *parent;
  };
  auto expandParameter = [](Ast &pattern, const AliasPattern *&alias) {
    while (alias && pattern && pattern->children.empty() &&
           (pattern->kind == NodeKind::TypeName || pattern->kind == NodeKind::Name)) {
      const auto &parameters = alias->definition.decl->generics;
      auto parameter = std::ranges::find(parameters, pattern->text, &Parameter::name);
      if (parameter == parameters.end()) break;
      pattern = alias->arguments[parameter - parameters.begin()];
      alias = alias->parent;
    }
  };
  auto inferValue = [&](Ast pattern, std::pair<Type *, Constant *> value, const AliasPattern *alias) {
    expandParameter(pattern, alias);
    if (alias || !pattern || (pattern->kind != NodeKind::TypeName && pattern->kind != NodeKind::Name) ||
        !pattern->children.empty() || !valueNames.contains(pattern->text))
      return;
    auto [it, inserted] = inferredValues.emplace(pattern->text, value);
    consistent &= inserted || it->second == value;
  };
  auto infer = [&](auto &&recurse, Ast pattern, Type *actual, const AliasPattern *alias = nullptr) -> void {
    if (!actual) return;
    expandParameter(pattern, alias);
    if (pattern->kind == NodeKind::TypeName && !alias && pattern->children.empty() &&
        typeNames.contains(pattern->text)) {
      auto [it, inserted] = subst.emplace(pattern->text, actual);
      consistent &= inserted || it->second == actual;
    } else if (pattern->kind == NodeKind::TypeName && !pattern->children.empty()) {
      const auto &patternFile = *(alias ? alias->definition.file : def.file);
      if (p.isCoreTuple(patternFile, pattern->text)) {
        if (actual->kind == Kind::Tuple && recordPack(pattern, actual->parts.size())) return;
        if (actual->kind == Kind::Tuple && pattern->children.size() == actual->parts.size())
          for (std::size_t i = 0; i < pattern->children.size(); ++i)
            recurse(recurse, pattern->children[i], actual->parts[i], alias);
        return;
      }
      auto matches = p.resolve(patternFile, pattern->text, pattern->span);
      if (matches.size() != 1) return;
      const auto &match = matches.front();
      if (match.decl->kind == DeclKind::Alias) {
        if (pattern->children.size() != match.decl->generics.size()) return;
        for (auto *outer = alias; outer; outer = outer->parent)
          if (outer->definition.decl == match.decl) return; // Instantiation diagnoses cyclic aliases.
        AliasPattern expansion{match, pattern->children, alias};
        recurse(recurse, match.decl->type, actual, &expansion);
        return;
      }
      if ((actual->kind != Kind::Class && actual->kind != Kind::Enum) || match.decl != actual->def.decl)
        return;
      const auto &parameters = actual->def.decl->generics;
      if (pattern->children.size() != parameters.size()) return;
      std::size_t typeIndex = 0;
      for (std::size_t i = 0; i < parameters.size(); ++i) {
        if (parameters[i].comptime)
          inferValue(pattern->children[i], actual->comptimeArguments.at(parameters[i].name), alias);
        else
          recurse(recurse, pattern->children[i], actual->parts[typeIndex++], alias);
      }
    } else if (pattern->kind == NodeKind::TypeArray && actual->kind == Kind::Array) {
      inferValue(pattern->children[0], {p.sizeTy, ConstantInt::get(p.sizeTy->ir, actual->count)}, alias);
      recurse(recurse, pattern->children[1], actual->parts[0], alias);
    } else if (pattern->kind == NodeKind::TypeTuple && actual->kind == Kind::Tuple &&
               pattern->children.size() == actual->parts.size()) {
      for (std::size_t i = 0; i < pattern->children.size(); ++i)
        recurse(recurse, pattern->children[i], actual->parts[i], alias);
    } else if (pattern->kind == NodeKind::TypeFunction && actual->kind == Kind::Function &&
               pattern->children.size() + 1 == actual->parts.size()) {
      for (std::size_t i = 0; i < pattern->children.size(); ++i)
        recurse(recurse, pattern->children[i], actual->parts[i], alias);
      recurse(recurse, pattern->type, actual->parts.back(), alias);
    } else if (pattern->kind == NodeKind::TypePrefix) {
      const auto &op = pattern->text;
      if (owningParameterMode(parameterMode(pattern)))
        recurse(recurse, pattern->children[0], actual, alias);
      else if (parameterMode(pattern) == ParameterMode::In ||
               parameterMode(pattern) == ParameterMode::Mut)
        recurse(recurse, pattern->children[0], actual->kind == Kind::Reference ? actual->parts[0] : actual, alias);
      else if (!actual->parts.empty() && (((op == "*" || op == "*const") && actual->kind == Kind::Pointer) ||
               ((op == "[]" || op == "[]const") && actual->kind == Kind::Slice) ||
               (op == "?" && actual->kind == Kind::Optional) ||
               (op == "!" && actual->kind == Kind::Result) || (op == "^" && actual->kind == Kind::Box)))
        recurse(recurse, pattern->children[0], actual->parts[0], alias);
    }
  };
  {
    std::vector<std::pair<std::string, Type *>> untyped;
    auto inferArgument = [&](auto &&recurse, Ast pattern, const Ast &node, bool outer,
                             const AliasPattern *alias = nullptr) -> void {
      const auto mode = outer ? parameterMode(pattern) : ParameterMode::Value;
      const bool borrowed = mode == ParameterMode::In || mode == ParameterMode::Mut;
      if (auto *actual = borrowed ? referenceHint(node) : hint(node)) {
        infer(infer, pattern, actual, alias);
        return;
      }
      if (auto *actual = standaloneLambdaType(p, node, [&](const Ast &type) { return parseType(type); })) {
        infer(infer, pattern, actual, alias);
        return;
      }
      expandParameter(pattern, alias);
      if (outer && parameterMode(pattern) != ParameterMode::Value)
        pattern = pattern->children.front();
      expandParameter(pattern, alias);
      if (node->kind == NodeKind::Tuple && pattern->kind == NodeKind::TypeTuple) {
        if (pattern->children.size() != node->children.size()) {
          consistent = false;
          return;
        }
        for (std::size_t k = 0; k < node->children.size(); ++k)
          recurse(recurse, pattern->children[k], node->children[k], false, alias);
        return;
      }
      if (pattern->kind != NodeKind::TypeName) return;
      if (!alias && pattern->children.empty() && typeNames.contains(pattern->text)) {
        if (mathInteger(node)) {
          untyped.emplace_back(pattern->text, p.integer(32, true));
        } else if (contextualFloat(node)) {
          untyped.emplace_back(pattern->text, p.canonical.at("f64"));
        }
        return;
      }
      if (node->kind != NodeKind::Tuple) return;
      const auto &patternFile = *(alias ? alias->definition.file : def.file);
      if (p.isCoreTuple(patternFile, pattern->text)) {
        if (recordPack(pattern, node->children.size())) return;
        if (pattern->children.size() != node->children.size()) {
          consistent = false;
          return;
        }
        for (std::size_t i = 0; i < pattern->children.size(); ++i)
          recurse(recurse, pattern->children[i], node->children[i], false, alias);
        return;
      }
      auto matches = p.resolve(patternFile, pattern->text, pattern->span);
      if (matches.size() != 1 || matches.front().decl->kind != DeclKind::Alias) return;
      const auto &match = matches.front();
      if (pattern->children.size() != match.decl->generics.size()) return;
      for (auto *parent = alias; parent; parent = parent->parent)
        if (parent->definition.decl == match.decl) return;
      AliasPattern expansion{match, pattern->children, alias};
      recurse(recurse, match.decl->type, node, false, &expansion);
    };
    for (std::size_t j = 0; j < d.params.size(); ++j)
      inferArgument(inferArgument, d.params[j].type, argumentExpression(n->children[j + 1]), true);
    // Untyped literals adapt to bindings from typed elements or other parameters.
    for (const auto &[name, type] : untyped) subst.try_emplace(name, type);
  }
  return consistent;
}

Type *Body::constructorHint(const Ast &n, Type *object) {
  auto constructors = p.methods(object, "init", false);
  if (constructors.empty())
    return object->fields.empty() && n->children.size() == 1 ? object : nullptr;
  auto *status = invoke(n, constructors, {}, ValueAt{object, nullptr, nullptr, true},
                        object, false, nullptr, true).type;
  if (!status) return nullptr;
  if (status == p.voidTy) return object;
  if (status->kind == Kind::Result && status->parts[0] == p.voidTy)
    return p.aggregate(Kind::Result, {object});
  return nullptr;
}

// Select one canonical class instance before normal constructor overload
// resolution. A concrete contextual identity takes precedence over deduction;
// an explicit class argument list remains handled by Program::named.
Type *Body::inferClassConstruction(const Ast &n, Definition definition, Type *expected, bool required) {
  const auto &decl = *definition.decl;
  if (decl.generics.empty()) return p.nominal(definition, {});
  if (!expected && localConstruction && localConstruction->initializer == n.get())
    expected = localConstruction->expected;
  while (expected && (expected->kind == Kind::Result || expected->kind == Kind::Optional))
    expected = expected->parts[0];
  if (expected && expected->kind == Kind::Class && expected->def.decl == definition.decl)
    return expected;

  std::vector<const Decl *> constructors;
  auto collect = [&](auto &&self, const std::vector<Decl> &members) -> void {
    for (const auto &member : members) {
      if (member.kind == DeclKind::Conditional) {
        self(self, member.members);
        self(self, member.otherwise);
      } else if (member.kind == DeclKind::Function && member.name == "init" &&
                 !member.associated && acceptsArity(member, n->children.size() - 1) &&
                 (member.visible || (owner && owner->def.decl == definition.decl))) {
        constructors.push_back(&member);
      }
    }
  };
  collect(collect, decl.members);
  std::vector<Type *> instances;
  for (const auto *original : constructors) {
    auto expanded = p.specializePacks({definition.file, original}, n->children.size() - 1);
    const auto *init = expanded.decl;
    std::set<std::string> typeNames, valueNames;
    for (const auto &g : decl.generics) {
      // A constructor-local type parameter cannot deduce a shadowed class
      // parameter. Such a class must be determined by independent context.
      if (std::ranges::find(init->generics, g.name, &Parameter::name) != init->generics.end()) continue;
      (g.comptime ? valueNames : typeNames).insert(g.name);
    }
    bool markers = true;
    for (std::size_t i = 0; i < init->params.size(); ++i)
      markers &= argumentModeMatches(n->children[i + 1], parameterMode(init->params[i].type));
    if (!markers) continue;
    Types subst;
    Constants inferred, constants;
    if (!inferCallArguments(n, {definition.file, init}, typeNames, valueNames, subst, inferred)) continue;
    std::vector<Type *> arguments;
    bool complete = true;
    for (const auto &g : decl.generics) {
      if (!g.comptime) {
        if (!subst.contains(g.name) || p.hasReference(subst.at(g.name))) { complete = false; break; }
        arguments.push_back(subst.at(g.name));
        continue;
      }
      auto it = inferred.find(g.name);
      if (it == inferred.end()) { complete = false; break; }
      // Use the same checked scalar conversion as ordinary generic calls.
      auto *t = p.type(g.type, *definition.file, subst, constants);
      if (it->second.first == t) constants.emplace(g.name, it->second);
      else if (t->kind == Kind::Int && it->second.first->kind == Kind::Int) {
        auto value = cast<ConstantInt>(it->second.second)->getValue();
        value = it->second.first->sign ? value.sext(value.getBitWidth() + 1)
                                        : value.zext(value.getBitWidth() + 1);
        if (!fits(value, t->bits, t->sign)) { complete = false; break; }
        constants.emplace(g.name, std::pair<Type *, Constant *>{t, ConstantInt::get(t->ir, value.sextOrTrunc(t->bits))});
      } else { complete = false; break; }
    }
    if (!complete) continue;
    auto *object = p.nominal(definition, arguments, false, constants);
    subst["Self"] = object;
    for (const auto &g : decl.generics)
      if (!g.comptime && g.type && !p.satisfies(subst.at(g.name), g.type, *definition.file, subst, constants))
        complete = false;
    if (!complete) continue;
    // Only a constructor in the actually selected comptime branch counts.
    // Probe that candidate using ordinary call compatibility, not a
    // class-specific implicit conversion or argument evaluation.
    auto active = p.methods(object, "init", false);
    auto match = std::ranges::find(active, original, [](const Definition &d) { return d.decl; });
    if (match == active.end()) continue;
    auto probe = invoke(n, {*match}, {}, ValueAt{object, nullptr, nullptr, true},
                        object, false, nullptr, true);
    if (!probe.type) continue;
    if (std::ranges::find(instances, object) == instances.end()) instances.push_back(object);
  }
  if (instances.size() == 1) return instances.front();
  if (!required) return nullptr;
  fail(n->span, instances.empty()
      ? "cannot infer class type arguments; supply explicit type arguments or a concrete context"
      : "ambiguous class type arguments; supply explicit type arguments or a concrete context", "E202");
}

// A variable-width field must end unambiguously before the next literal.
struct ScanPart {
  enum Operation : unsigned { Literal, Space, Field };
  Operation operation;
  std::string literal;
  std::size_t width = 0;
  unsigned radix = 10;
};

static std::vector<ScanPart> compileScanPattern(const Ast &pattern, const Decl &decl,
                                                const Types &bindings) {
  if (pattern->kind != NodeKind::Text)
    fail(pattern->span, "scan requires a literal pattern", "E202");
  std::string_view text = pattern->text;
  unsigned previousRadix = 0;
  bool previousFloat = false;
  std::size_t fields = 0;
  std::vector<ScanPart> plan;
  std::string literal;
  auto flush = [&] {
    if (!literal.empty()) {
      plan.push_back({ScanPart::Literal, std::move(literal)});
      literal.clear();
    }
  };
  auto invalid = [&](const char *message) { fail(pattern->span, message, "E202"); };
  while (!text.empty()) {
    if (text.starts_with("{{") || text.starts_with("}}")) {
      literal.push_back(text.front());
      text.remove_prefix(2);
      previousRadix = 0;
    } else if (text.front() == '{') {
      if (previousRadix) invalid("adjacent variable-width scan fields");
      text.remove_prefix(1);
      if (fields >= decl.generics.size()) invalid("scan field count does not match target count");
      const auto kind = bindings.at(decl.generics[fields].name)->kind;
      if (kind != Kind::Int && kind != Kind::Float && kind != Kind::Char && kind != Kind::Text)
        invalid("scan requires integer, floating, char or owning string targets");
      unsigned radix = 10;
      std::size_t width = 0;
      if (text.starts_with(":")) {
        text.remove_prefix(1);
        if (!text.empty() && text.front() >= '0' && text.front() <= '9') {
          auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), width);
          if (error != std::errc{} || !width || width > 1048576)
            invalid("invalid scan field width");
          text.remove_prefix(end - text.data());
        }
        if (text.empty()) invalid("unterminated scan field");
        const char spec = text.front();
        if (kind == Kind::Float && std::string_view("feg").find(spec) == text.npos)
          invalid("unsupported floating scan field");
        if (kind == Kind::Int && std::string_view("bodxX").find(spec) == text.npos)
          invalid("unsupported integer scan field");
        if (kind == Kind::Char && spec != 'c') invalid("character scan requires c");
        if (kind == Kind::Text && spec != 's') invalid("string scan requires s");
        switch (spec) {
        case 'b': radix = 2; break;
        case 'o': radix = 8; break;
        case 'd': break;
        case 'x': case 'X': radix = 16; break;
        default: break;
        }
        text.remove_prefix(1);
      }
      if (!text.starts_with("}")) invalid("expected closing scan brace");
      text.remove_prefix(1);
      ++fields;
      flush();
      plan.push_back({ScanPart::Field, {}, width, radix});
      if (kind == Kind::Char && width > 1) invalid("character scan width must be one scalar");
      if (kind == Kind::Text && !width && text.starts_with("{") && !text.starts_with("{{"))
        invalid("adjacent variable-width scan fields");
      previousRadix = width || kind == Kind::Char || kind == Kind::Text ? 0 : radix;
      previousFloat = kind == Kind::Float;
    } else {
      const char c = text.front();
      if (c == '}') invalid("unmatched closing scan brace");
      if (previousRadix && previousFloat && (c == '.' || c == 'e' || c == 'E'))
        invalid("scan delimiter conflicts with a floating field");
      if (previousRadix && ((c >= '0' && c <= '9' && unsigned(c - '0') < previousRadix) ||
          (previousRadix == 16 && ((c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')))))
        invalid("scan delimiter cannot start with a digit in the field radix");
      if (c == ' ' || ('\t' <= c && c <= '\r')) {
        flush();
        if (plan.empty() || plan.back().operation != ScanPart::Space)
          plan.push_back({ScanPart::Space, {}});
      } else {
        literal.push_back(c);
      }
      text.remove_prefix(1);
      previousRadix = 0;
    }
  }
  if (decl.generics.size() != fields) invalid("scan field count does not match target count");
  flush();
  return plan;
}

// Position of the template in a resolved standard output signature.
// Ordinary string output and dynamic FormatArg slices are separate overloads.
static std::optional<unsigned> outputPatternIndex(const Definition &def) {
  const auto &d = *def.decl;
  if (d.expandedPackName.empty() || !def.file->standard || def.file->package != "fmt") return {};
  if (d.name == "writeTo") return 1;
  if (d.name == "format" || d.name == "print" || d.name == "println" ||
      d.name == "eprint" || d.name == "eprintln") return 0;
  return {};
}

static bool staticFormatArgument(Type *type) {
  if (type->kind == Kind::Reference) type = type->parts.front();
  return type->kind == Kind::Int || type->kind == Kind::Float || type->kind == Kind::Bool ||
         type->kind == Kind::Char || type->kind == Kind::Text || type->kind == Kind::View;
}

// Keep validation and lowering on one parsed representation. Literal
// operations retain the existing write boundaries, including escaped braces.
struct OutputPart {
  std::string literal;
  std::optional<std::size_t> argument;
  std::uint64_t width = 0;
  int precision = -1;
  // Private std/fmt OutputPart ABI: Left, Center, ZeroFill, Sign.
  unsigned flags = 0;
  unsigned style = 0;
};

static std::vector<OutputPart> compileOutputPattern(const Ast &pattern, ArrayRef<Type *> params,
                                                    unsigned sizeBits) {
  if (pattern->kind != NodeKind::Text)
    fail(pattern->span, "static output requires a literal format pattern", "E202");
  const std::string_view text = pattern->text;
  std::vector<OutputPart> plan;
  std::vector<bool> used(params.size() - 1);
  std::size_t next = 0;
  bool indexed = false;
  auto invalid = [&](const char *message) { fail(pattern->span, message, "E202"); };
  std::size_t pos = 0, literalStart = 0;
  auto literal = [&](std::size_t start, std::size_t length) {
    if (length) plan.push_back(OutputPart{std::string(text.substr(start, length)), {}});
  };
  auto eat = [&](char ch) {
    if (pos == text.size() || text[pos] != ch) return false;
    ++pos;
    return true;
  };
  auto number = [&]() -> std::optional<std::uint64_t> {
    std::uint64_t value = 0;
    const auto *start = text.data() + pos;
    auto [end, error] = std::from_chars(start, text.data() + text.size(), value);
    if (error == std::errc::result_out_of_range) invalid("format number out of range");
    if (end == start) return {};
    pos += end - start;
    return value;
  };
  while (pos < text.size()) {
    const auto brace = pos;
    const char ch = text[pos++];
    if (ch != '{' && ch != '}') continue;
    literal(literalStart, brace - literalStart);
    if (eat(ch)) {
      literal(brace, 1);
      literalStart = pos;
      continue;
    }
    if (ch == '}') invalid("unmatched closing format brace");
    auto index = number();
    if (index ? next != 0 : indexed) invalid("cannot mix indexed and sequential format fields");
    indexed = index.has_value();
    const auto selected = index ? *index : next++;
    if (selected >= used.size()) invalid("format field has no corresponding argument");
    used[selected] = true;
    OutputPart part{{}, static_cast<std::size_t>(selected)};
    auto *type = params[selected + 1];
    if (type->kind == Kind::Reference) type = type->parts.front();
    const bool integer = type->kind == Kind::Int;
    const bool floating = type->kind == Kind::Float;
    if (eat(':')) {
      if (eat('+')) {
        if (!integer && !floating) invalid("format sign requires a number");
        part.flags |= 8;
      }
      if (eat('<')) part.flags |= 1;
      else if (!eat('>') && eat('^')) part.flags |= 2;
      if (pos < text.size() && text[pos] == '0') part.flags |= 4;
      part.width = number().value_or(0);
      if (sizeBits < 64 && part.width >= (std::uint64_t(1) << sizeBits))
        invalid("format width out of range for the target");
      if (eat('.')) {
        auto digits = number();
        if (!digits || *digits > 64 || !floating) invalid("invalid floating format precision");
        part.precision = static_cast<int>(*digits);
      }
      if (pos < text.size() && text[pos] != '}') {
        const char spec = text[pos++];
        if (std::string_view("bodxX").find(spec) != text.npos) {
          if (!integer) invalid("integer format requires an integer argument");
        } else if (std::string_view("feg").find(spec) != text.npos) {
          if (!floating) invalid("floating format requires a floating argument");
        } else invalid("unknown output format specifier");
        part.style = static_cast<unsigned char>(spec);
      }
    }
    if (!eat('}')) invalid("expected closing format brace");
    plan.push_back(std::move(part));
    literalStart = pos;
  }
  literal(literalStart, text.size() - literalStart);
  if (std::ranges::find(used, false) != used.end()) invalid("unused static format argument");
  return plan;
}

static Constant *fmtPlanText(Program &p, const std::string &text) {
  return ConstantStruct::get(cast<StructType>(p.viewTy->ir),
                             {p.bytes(text), ConstantInt::get(p.sizeTy->ir, text.size())});
}

template <typename Part, typename Encode>
static Constant *fmtPlanConstant(Program &p, Type *slice, const std::vector<Part> &parts, Span span,
                                 StringRef name, Encode encode) {
  auto *step = slice->parts.front();
  p.ensureSized(step, span);
  auto *layout = dyn_cast<StructType>(step->ir);
  if (!layout) fail(span, "incompatible standard fmt plan", "E290");
  SmallVector<Constant *> entries;
  for (const auto &part : parts) {
    auto values = encode(part);
    if (values.size() != step->fields.size())
      fail(span, "incompatible standard fmt plan layout", "E290");
    SmallVector<Constant *> fields(layout->getNumElements());
    for (const auto &field : step->fields) {
      auto item = std::ranges::find_if(values, [&](const auto &value) { return value.first == field.decl->name; });
      if (item == values.end() || layout->getElementType(field.index) != item->second->getType())
        fail(span, "incompatible standard fmt plan field", "E290");
      fields[field.index] = item->second;
    }
    if (std::ranges::find(fields, nullptr) != fields.end())
      fail(span, "incompatible standard fmt plan layout", "E290");
    entries.push_back(ConstantStruct::get(layout, fields));
  }
  auto *array = ArrayType::get(layout, entries.size());
  auto *global = new GlobalVariable(*p.module, array, true, GlobalValue::PrivateLinkage,
                                    ConstantArray::get(array, entries), name);
  global->setUnnamedAddr(GlobalValue::UnnamedAddr::Global);
  return ConstantStruct::get(cast<StructType>(slice->ir), {global, ConstantInt::get(p.sizeTy->ir, entries.size())});
}

static Constant *outputPlanConstant(Program &p, Type *slice, const std::vector<OutputPart> &parts, Span span) {
  auto size = [&](std::uint64_t v) { return ConstantInt::get(p.sizeTy->ir, v); };
  auto byte = [&](unsigned v) { return ConstantInt::get(p.integer(8, false)->ir, v); };
  return fmtPlanConstant(p, slice, parts, span, "fmt.output.plan", [&](const OutputPart &part) {
    return std::array<std::pair<std::string_view, Constant *>, 6>{{
        {"literal", fmtPlanText(p, part.literal)}, {"index", size(part.argument ? *part.argument : ~std::uint64_t(0))},
        {"width", size(part.width)}, {"precision", ConstantInt::getSigned(p.integer(32, true)->ir, part.precision)},
        {"flags", byte(part.flags)}, {"style", byte(part.style)}}};
  });
}

static Constant *scanPlanConstant(Program &p, Type *slice, const std::vector<ScanPart> &parts, Span span) {
  return fmtPlanConstant(p, slice, parts, span, "fmt.scan.plan", [&](const ScanPart &part) {
    auto byte = [&](unsigned v) { return ConstantInt::get(p.integer(8, false)->ir, v); };
    return std::array<std::pair<std::string_view, Constant *>, 4>{{
        {"literal", fmtPlanText(p, part.literal)}, {"width", ConstantInt::get(p.sizeTy->ir, part.width)},
        {"radix", byte(part.radix)}, {"operation", byte(part.operation)}}};
  });
}

ValueAt Body::invoke(const Ast &n, const std::vector<Definition> &defs, const std::vector<Ast> &args,
                     std::optional<ValueAt> receiver, Type *classType, bool delegation, DeferRegistration *defer,
                     bool typeOnly, ValueAt *comparisonMiddle) {
  if (auto expanded = expandPackArguments(n))
    return invoke(expanded, defs, args, receiver, classType, delegation, defer, typeOnly, comparisonMiddle);
  struct Candidate {
    Definition definition;
    Types substitutions;
    Constants constants;
    std::vector<Type *> parameters;
    std::vector<unsigned> ranks;
  };
  std::vector<Candidate> candidates;
  const bool markedReceiver = n->text == "#";
  // Intrinsic calls for indexing, iteration and allocation have no source callee.
  const bool sourceReceiver = receiver && n->kind == NodeKind::Call &&
                              !n->children.empty() && n->children.front();
  bool receiverMismatch = false;
  bool missingReceiverMarker = false;
  bool consumingMismatch = false;
  auto receiverSyntax = sourceReceiver ? n->children.front() : Ast{};
  if (receiverSyntax && receiverSyntax->kind == NodeKind::Generic)
    receiverSyntax = receiverSyntax->children.front();
  const bool explicitConsumption = receiverSyntax && receiverSyntax->kind == NodeKind::Member &&
                                   receiverSyntax->children.front()->kind == NodeKind::Move;
  if (markedReceiver && (!receiver || !receiver->writable)) {
    if (typeOnly) return {};
    rejectWritableMarker(n);
  }
  Ast mismatchedMarker, invalidMoveArgument, invalidValueArgument;
  ParameterMode invalidOwnershipMode = ParameterMode::Move;
  Type *invalidValueType = nullptr;
  std::vector<Definition> contextualClosures;
  auto *hints = p.options.editorHints;
  const bool queryCallables = !typeOnly && hints && hints->callableContexts && n->span.source &&
                             n->span.source->path == hints->source;
  auto genericForParameter = [](const Decl &decl, std::size_t index) -> const Parameter * {
    auto syntax = decl.params[index].type;
    if (parameterMode(syntax) != ParameterMode::Value) syntax = syntax->children.front();
    if (syntax->kind != NodeKind::TypeName || !syntax->children.empty()) return nullptr;
    auto generic = std::ranges::find(decl.generics, syntax->text, &Parameter::name);
    return generic != decl.generics.end() && !generic->comptime ? &*generic : nullptr;
  };
  auto recordCallable = [&](unsigned index, const Ast &bound, Type *signature, ParameterMode passing,
                            bool selected) {
    EditorHints::Callable info{n->span.begin, index, passing, bound->callableReceiver, {},
                               bindingType(signature->parts.back(), n->span.source), signature->count, selected};
    for (std::size_t i = 0; i + 1 < signature->parts.size(); ++i) {
      auto name = bound->parameters[i].name;
      auto type = bindingType(signature->parts[i], n->span.source);
      if (callableParameterMode(signature, i) == ParameterMode::Move) type = "move " + type;
      if (callableParameterMode(signature, i) == ParameterMode::Owned) type = "owned " + type;
      info.parameters.emplace_back(std::move(name), std::move(type));
    }
    hints->callables.push_back(std::move(info));
  };
  for (auto def : defs) {
    if (def.decl->kind != DeclKind::Function || !acceptsArity(*def.decl, n->children.size() - 1)) continue;
    std::size_t typeCount = 0;
    if (hasTypePack(*def.decl) && !hasValuePack(*def.decl)) {
      // The tuple remains a single argument. Only its static arity is
      // used here; normal generic deduction still checks each component.
      const auto fixed = def.decl->generics.size() - 1;
      if (args.size() > fixed) typeCount = args.size() - fixed;
      else {
        Types scratchTypes;
        Constants scratchValues;
        std::optional<std::size_t> arity;
        if (!inferCallArguments(n, def, {}, {}, scratchTypes, scratchValues, &arity)) continue;
        typeCount = arity.value_or(0);
      }
    }
    def = p.specializePacks(def, n->children.size() - 1, typeCount);
    const auto &d = *def.decl;
    if (classType && (!d.visible || !def.publicPath) && owner != classType) continue;
    if (sourceReceiver && (d.consumingReceiver != explicitConsumption ||
                           (d.consumingReceiver && !def.receiverPath.empty()))) {
      consumingMismatch = true;
      continue;
    }
    if (receiver && !d.readOnly && !receiver->writable) continue;
    if (markedReceiver && (d.readOnly || d.consumingReceiver)) {
      receiverMismatch = true;
      continue;
    }
    if (args.size() > d.generics.size()) continue;
    if (sourceReceiver && !markedReceiver && !d.readOnly && !d.consumingReceiver && d.name != "init") {
      missingReceiverMarker = true;
      continue;
    }
    auto *declaring = def.declaringType ? def.declaringType : classType;
    Types subst = declaring ? p.classTypes(declaring) : Types{};
    Constants constants = declaring ? declaring->comptimeArguments : Constants{};
    std::set<std::string> typeNames, valueNames;
    for (std::size_t i = args.size(); i < d.generics.size(); ++i) {
      const auto &g = d.generics[i];
      (g.comptime ? valueNames : typeNames).insert(g.name);
    }
    Constants inferredValues;
    bool consistent = args.size() == d.generics.size() ||
                      inferCallArguments(n, def, typeNames, valueNames, subst, inferredValues);
    if (!consistent) continue;
    auto typeReady = [&](auto &&self, const Ast &node) -> bool {
      if (!node) return true;
      if (node->kind == NodeKind::TypeName && typeNames.contains(node->text) && !subst.contains(node->text))
        return false;
      return self(self, node->type) &&
             std::ranges::all_of(node->children, [&](const Ast &child) { return self(self, child); });
    };
    for (unsigned i = 0; i < d.generics.size(); ++i) {
      const auto &g = d.generics[i];
      if (!g.comptime) {
        if (i < args.size()) subst[g.name] = parseType(args[i]);
        continue;
      }
      if (!typeReady(typeReady, g.type)) {
        consistent = false;
        break;
      }
      auto *t = p.type(g.type, *def.file, subst, constants);
      if (t->kind != Kind::Int && t->kind != Kind::Bool && t->kind != Kind::Float && t->kind != Kind::Char)
        fail(g.span, "comptime generic values currently require scalar types", "E290");
      if (i < args.size()) {
        constants[g.name] = p.genericValue(args[i], lexicalFile(), t, generics, visibleConstants());
      } else if (auto it = inferredValues.find(g.name); it != inferredValues.end()) {
        if (it->second.first == t) constants[g.name] = it->second;
        else if (t->kind == Kind::Int && it->second.first->kind == Kind::Int) {
          auto value = cast<ConstantInt>(it->second.second)->getValue();
          value = it->second.first->sign ? value.sext(value.getBitWidth() + 1)
                                          : value.zext(value.getBitWidth() + 1);
          if (!fits(value, t->bits, t->sign)) {
            consistent = false;
            break;
          }
          constants[g.name] = {t, ConstantInt::get(t->ir, value.sextOrTrunc(t->bits))};
        } else {
          consistent = false;
          break;
        }
      } else {
        consistent = false;
        break;
      }
    }
    if (!consistent) continue;
    // Resolve the callable context once the other arguments have supplied
    // its types. Only lower a capturing lambda for a single candidate.
    for (std::size_t i = 0; i < d.params.size(); ++i) {
      const auto &lambda = argumentExpression(n->children[i + 1]);
      if (lambda->kind != NodeKind::Lambda) continue;
      const bool capturing = !lambda->children.empty();
      if (capturing && (typeOnly || parameterMode(d.params[i].type) == ParameterMode::Mut)) continue;
      const auto *generic = genericForParameter(d, i);
      if (!generic || subst.contains(generic->name)) continue;
      for (auto bound = generic->type; bound; bound = bound->tail) {
        if (bound->kind != NodeKind::TypeFunction) continue;
        if (!typeReady(typeReady, bound)) continue;
        auto *signature = p.type(bound, *def.file, subst, constants);
        if (signature->cAbi || signature->parts.size() != lambda->parameters.size() + 1) continue;
        bool matches = !lambda->type || parseType(lambda->type) == signature->parts.back();
        for (std::size_t j = 0; matches && j < lambda->parameters.size(); ++j) {
          const auto &annotation = lambda->parameters[j].type;
          if (!annotation) continue;
          matches = parseType(annotation) == signature->parts[j] &&
                    parameterMode(annotation) == callableParameterMode(signature, j);
        }
        if (!matches) continue;
        if (!capturing) {
          subst.emplace(generic->name, signature);
        } else if (defs.size() == 1) {
          subst.emplace(generic->name, this->lambda(lambda, signature, true).type);
        } else if (contextualClosures.empty() || contextualClosures.back().decl != def.decl) {
          contextualClosures.push_back(def);
        }
        break;
      }
    }
    if (queryCallables)
      for (unsigned i = 0; i < d.params.size(); ++i)
        if (const auto *generic = genericForParameter(d, i))
          for (auto bound = generic->type; bound; bound = bound->tail)
            if (bound->kind == NodeKind::TypeFunction && typeReady(typeReady, bound))
              recordCallable(i, bound, p.type(bound, *def.file, subst, constants),
                             parameterMode(d.params[i].type), false);
    if (std::ranges::any_of(d.generics, [&](const Parameter &g) { return !g.comptime && !subst.contains(g.name); }))
      continue;
    bool valid = true;
    for (const auto &g : d.generics)
      if (g.type && !g.comptime) valid &= p.satisfies(subst.at(g.name), g.type, *def.file, subst, constants);
    if (!valid) continue;
    std::optional<unsigned> invalidMove;
    auto parameters = p.parameters(def, subst, declaring, constants, &invalidMove);
    if (invalidMove) {
      const auto mode = parameterMode(d.params[*invalidMove].type);
      if (auto argument = n->children[*invalidMove + 1]; argumentModeMatches(argument, mode)) {
        invalidMoveArgument = argument;
        invalidOwnershipMode = mode;
      }
      continue;
    }
    // Apply the formatter's domain before ranking. In particular a
    // writable FormatArg slice must still select the dynamic overload.
    if (!classType) {
      if (auto index = outputPatternIndex(def))
        if (!llvm::all_of(ArrayRef<Type *>(parameters).drop_front(*index + 1), staticFormatArgument))
          continue;
    }
    Candidate c{def, subst, constants, std::move(parameters), {}};
    if (receiver) c.ranks.push_back(receiver->writable && d.readOnly);
    unsigned offset = receiver ? 1 : 0;
    for (unsigned i = 0; i < d.params.size(); ++i) {
      auto *t = c.parameters[offset + i];
      auto syntax = n->children[i + 1];
      if (!argumentModeMatches(syntax, parameterMode(d.params[i].type))) {
        mismatchedMarker = syntax;
        valid = false;
        break;
      }
      auto a = argumentExpression(syntax);
      const bool contextualAggregate = a->kind == NodeKind::Fields && a->children.size() == a->names.size();
      auto *target = t->parameterMode == ParameterMode::Value ? t : t->parts[0];
      if (contextualAggregate && target->kind != Kind::Class) {
        valid = false;
        break;
      }
      if (a->kind == NodeKind::Lambda && !a->children.empty() &&
          (t->parameterMode == ParameterMode::Value ? t : t->parts[0])->kind != Kind::Closure) {
        valid = false;
        break;
      }
      auto *from = t->kind == Kind::Reference ? referenceHint(a) : hint(a);
      if (!from)
        from = standaloneLambdaType(p, a, [&](const Ast &type) { return parseType(type); });
      // Context can select the precision of a floating literal, but it
      // cannot turn it into an unrelated type such as a slice.
      if (!from && contextualFloat(a)) {
        auto *payload = target;
        while (payload->kind == Kind::Optional || payload->kind == Kind::Result)
          payload = payload->parts.front();
        if (payload->kind != Kind::Float) {
          valid = false;
          break;
        }
      }
      if (t->parameterMode != ParameterMode::Value) {
        // A forwarded loan of the same data type is just as exact as
        // borrowing a fresh place. Do not tie it with a view conversion.
        const bool exact = from && (from == t->parts[0] ||
            (from->kind == Kind::Reference && from->parts == t->parts && (t->readOnly || !from->readOnly)));
        if (!from || exact || (p.scopedViewInput(t) && p.canAdaptViewInput(from, t->parts[0]))) {
          c.ranks.push_back(exact ? 1 : 2);
          continue;
        }
        auto *source = from->kind == Kind::Reference ? from->parts[0] : from;
        if (t->parameterMode == ParameterMode::In &&
            (p.canNarrowAddressPermission(source, t->parts[0]) ||
             p.canAdaptInterfacePointer(source, t->parts[0], a->span))) {
          c.ranks.push_back(3);
          continue;
        }
        valid = false;
        break;
      }
      if (!from && a->kind == NodeKind::Unary && a->text == "raw") {
        // Address-of always produces a pointer, even when the pointee type
        // cannot be inferred before selecting the overload.
        auto *target = t;
        while (target->kind == Kind::Optional || target->kind == Kind::Result)
          target = target->parts[0];
        if (target->kind != Kind::Pointer) {
          valid = false;
          break;
        }
      }
      auto math = mathInteger(a);
      unsigned rank = 0;
      for (;;) {
        if (from == t) break;
        if (math && t->kind == Kind::Int && fits(*math, t->bits, t->sign)) {
          // An unconstrained integer literal defaults to i32. Prefer that
          // candidate when several overloads accept the same literal.
          if (!from && fits(*math, 32, true) && t != p.integer(32, true)) ++rank;
          break;
        }
        if (a->kind == NodeKind::Null && t->kind == Kind::Optional) break;
        if (t->kind == Kind::Reference) {
          if (!from && a->kind != NodeKind::Null && !math) break;
          if (from && from->kind == Kind::Reference && t->parts == from->parts &&
              (t->readOnly || !from->readOnly)) {
            rank += t->readOnly && !from->readOnly;
            break;
          }
          valid = false;
          break;
        }
        if (!from && !math && a->kind != NodeKind::Null) break;
        if (p.canNarrowAddressPermission(from, t) || canWidenFunctionSafety(from, t) ||
            (t == p.viewTy && from == p.textTy) || p.canAdaptInterfacePointer(from, t, a->span)) {
          rank += 1;
          break;
        }
        if (t->kind == Kind::Optional || t->kind == Kind::Result) {
          rank += 2;
          t = t->parts[0];
          continue;
        }
        valid = false;
        break;
      }
      if (valid && parameterMode(d.params[i].type) == ParameterMode::Value &&
          !p.copyable(c.parameters[offset + i])) {
        invalidValueArgument = syntax;
        invalidValueType = c.parameters[offset + i];
        valid = false;
        break;
      }
      c.ranks.push_back(rank);
    }
    if (valid) candidates.push_back(std::move(c));
  }
  Candidate *best = nullptr;
  auto better = [&](const Candidate &a, const Candidate &b) {
    bool strict = false;
    for (std::size_t i = 0; i < a.ranks.size(); ++i) {
      if (a.ranks[i] > b.ranks[i]) return false;
      strict |= a.ranks[i] < b.ranks[i];
    }
    if (strict) return true;
    return receiver && a.definition.receiverPath.empty() && !b.definition.receiverPath.empty() &&
           a.definition.decl->readOnly == b.definition.decl->readOnly &&
           std::equal(a.parameters.begin() + 1, a.parameters.end(), b.parameters.begin() + 1,
                      b.parameters.end());
  };
  for (auto &a : candidates)
    if (std::ranges::none_of(candidates, [&](const auto &b) { return better(b, a); })) {
      if (best && typeOnly) return {};
      if (best) fail(n->span, "ambiguous overload", "E202");
      best = &a;
    }
  if (!best && typeOnly) return {};
  if (!contextualClosures.empty()) {
    if (!best && contextualClosures.size() == 1)
      return invoke(n, contextualClosures, args, receiver, classType, delegation, defer);
    fail(n->span, "ambiguous overload for capturing lambda", "E202");
  }
  if (!best) {
    if (receiverMismatch) rejectWritableMarker(n);
    if (missingReceiverMarker) requireWritableMarker(n);
    if (consumingMismatch)
      fail(n->span, "consuming calls require a move method on an explicitly moved owning receiver", "E230");
    if (invalidMoveArgument)
      fail(invalidMoveArgument->span, invalidOwnershipMode == ParameterMode::Owned
               ? "owned parameter requires an owning, movable type"
               : "move parameter requires an owning, movable type", "E230");
    if (invalidValueArgument)
      p.verifyValueParameter(invalidValueType, ParameterMode::Value, invalidValueArgument->span);
    if (mismatchedMarker) rejectArgumentMode(mismatchedMarker);
    std::string message = "no accessible overload matches the argument types and receiver";
    for (const auto &definition : defs) {
      const auto &candidate = *definition.decl;
      message += "\n  candidate " + candidate.name + "(";
      for (unsigned i = 0; i < candidate.params.size(); ++i) {
        if (i) message += ", ";
        message += candidate.params[i].name;
        if (const auto &type = candidate.params[i].type; type && !type->text.empty())
          message += ": " + type->text;
      }
      message += ")";
    }
    fail(n->span, message, "E202");
  }
  auto &d = *best->definition.decl;
  // Prove scalar expressions from lexical comptime values and immutable
  // package comptime declarations before evaluating them at the call site.
  Constants constantsInScope;
  if (!typeOnly && (d.comptime ||
      (best->definition.file->standard && best->definition.file->package == "fmt")))
    constantsInScope = visibleConstants();
  auto calleePath = [&](const Ast &callee) {
    return path(callee->kind == NodeKind::Generic ? callee->children.front() : callee);
  };
  std::set<std::string> staticNames;
  for (const auto &[name, unused] : constantsInScope) staticNames.insert(name);
  auto staticProjection = [&](auto &&self, const Ast &arg, const std::set<std::string> &names) -> bool {
    if (!arg || arg->kind != NodeKind::Member || arg->children.empty()) return false;
    const auto &base = arg->children.front();
    if (base->kind == NodeKind::Name && names.contains(base->text)) return true;
    if (self(self, base, names)) return true;
    auto name = path(base);
    if (name.empty()) return false;
    auto root = name.substr(0, name.find('.'));
    if (names.contains(root) || findLocal(root) >= 0) return false;
    if (owner && findLocal("self") >= 0 &&
        llvm::any_of(owner->fields, [&](const auto &field) { return field.decl->name == root; })) return false;
    // A module qualifier is not an aggregate value. The complete member
    // name is resolved separately by the ordinary module lookup below.
    if (!p.import(lexicalFile(), name).empty()) return false;
    auto definitions = p.resolve(lexicalFile(), name, arg->span);
    return definitions.size() == 1 && definitions[0].decl->kind == DeclKind::Global &&
           definitions[0].decl->comptime;
  };
  auto staticValue = [&](auto &&self, const Ast &arg, const std::set<std::string> &names) -> bool {
    if (!arg) return false;
    if (arg->kind == NodeKind::Text || arg->kind == NodeKind::Number ||
        arg->kind == NodeKind::Boolean || arg->kind == NodeKind::Character) return true;
    if (arg->kind == NodeKind::Unary) {
      if (arg->text != "+" && arg->text != "-" && arg->text != "!" && arg->text != "~") return false;
      return self(self, arg->children.front(), names);
    }
    if (arg->kind == NodeKind::Binary || arg->kind == NodeKind::Compare || arg->kind == NodeKind::If)
      return llvm::all_of(arg->children, [&](const Ast &child) { return self(self, child, names); });
    if (arg->kind == NodeKind::Index && arg->children.size() == 2) {
      // User-defined indexing can invoke runtime methods; only a fixed array
      // has intrinsic projection semantics that CTFE can prove here.
      auto *base = hint(arg->children.front());
      return base && base->kind == Kind::Array && self(self, arg->children[0], names) &&
             self(self, arg->children[1], names);
    }
    if (arg->kind == NodeKind::Block) {
      auto scope = names;
      for (const auto &statement : arg->children) {
        if (!statement || statement->kind != NodeKind::Binding || statement->text != "comptime" ||
            statement->names.size() != 1 || statement->children.size() != 1 ||
            !self(self, statement->children.front(), scope)) return false;
        scope.insert(statement->names.front());
      }
      return arg->tail && self(self, arg->tail, scope);
    }
    if (arg->kind == NodeKind::Switch) {
      if (arg->children.empty() || !self(self, arg->children.front(), names)) return false;
      return llvm::all_of(ArrayRef<Ast>(arg->children).drop_front(), [&](const Ast &arm) {
        if (!arm || arm->kind != NodeKind::Arm || !arm->tail || !self(self, arm->tail, names)) return false;
        return llvm::all_of(arm->children, [&](const Ast &pattern) {
          return pattern && (pattern->kind == NodeKind::PatternAny ||
              (pattern->kind == NodeKind::PatternValue && pattern->children.size() == 1 &&
               self(self, pattern->children.front(), names)));
        });
      });
    }
    const bool call = arg->kind == NodeKind::Call && !arg->children.empty();
    auto name = call ? calleePath(arg->children.front()) : path(arg);
    if (name.empty()) return false;
    auto root = name.substr(0, name.find('.'));
    if (!call && arg->kind == NodeKind::Name && names.contains(root)) return true;
    if (!call && staticProjection(staticProjection, arg, names)) return true;
    if (names.contains(root) || findLocal(root) >= 0) return false;
    if (owner && findLocal("self") >= 0 &&
        llvm::any_of(owner->fields, [&](const auto &field) { return field.decl->name == root; })) return false;
    auto definitions = p.resolve(lexicalFile(), name, arg->span);
    if (definitions.size() != 1 || !definitions[0].decl->comptime) return false;
    const auto &declaration = *definitions[0].decl;
    if (!call) return declaration.kind == DeclKind::Global;
    return declaration.kind == DeclKind::Function && !hasTypePack(declaration) && !hasValuePack(declaration) &&
           declaration.params.size() + 1 == arg->children.size() &&
           llvm::all_of(ArrayRef<Ast>(arg->children).drop_front(),
                        [&](const Ast &child) { return self(self, child, names); });
  };
  // A named comptime constant is as static as the literal it contains.
  // Only consult lexical compile-time bindings, never ordinary const locals.
  auto staticPattern = [&](const Ast &pattern) -> Ast {
    auto &constants = constantsInScope;
    const bool call = pattern->kind == NodeKind::Call && !pattern->children.empty();
    if (call && !llvm::all_of(ArrayRef<Ast>(pattern->children).drop_front(),
                              [&](const Ast &arg) { return staticValue(staticValue, arg, staticNames); })) return pattern;
    auto qualified = call ? calleePath(pattern->children.front()) : path(pattern);
    auto root = qualified.substr(0, qualified.find('.'));
    const bool expression = pattern->kind == NodeKind::If || pattern->kind == NodeKind::Block ||
                            pattern->kind == NodeKind::Switch || pattern->kind == NodeKind::Index ||
                            staticProjection(staticProjection, pattern, staticNames);
    if (!expression && qualified.empty()) return pattern;
    auto found = pattern->kind == NodeKind::Name ? constants.find(root) : constants.end();
    Type *type = nullptr;
    Constant *value = nullptr;
    if (expression) {
      if (!staticValue(staticValue, pattern, staticNames)) return pattern;
      std::tie(type, value) = p.evaluate(pattern, lexicalFile(), nullptr, generics, constants, this);
    } else if (found != constants.end()) {
      std::tie(type, value) = found->second;
    } else {
      // A runtime local or receiver field hides a package constant.
      if (findLocal(root) >= 0) return pattern;
      if (owner && findLocal("self") >= 0 &&
          llvm::any_of(owner->fields, [&](const auto &field) { return field.decl->name == root; }))
        return pattern;
      auto definitions = p.resolve(lexicalFile(), qualified, pattern->span);
      if (definitions.size() != 1 || !definitions[0].decl->comptime) return pattern;
      if (call) {
        if (definitions[0].decl->kind != DeclKind::Function ||
            definitions[0].decl->params.size() + 1 != pattern->children.size() ||
            hasTypePack(*definitions[0].decl) || hasValuePack(*definitions[0].decl))
          return pattern;
        std::tie(type, value) = p.evaluate(pattern, lexicalFile(), nullptr, generics, constants, this);
      } else {
        if (definitions[0].decl->kind != DeclKind::Global) return pattern;
        auto &global = p.global(definitions[0]);
        type = global.type;
        value = global.ir->getInitializer();
      }
    }
    if (type != p.textTy && type != p.viewTy) return pattern;
    auto *address = value->getAggregateElement(0u);
    auto *length = dyn_cast_or_null<ConstantInt>(value->getAggregateElement(1u));
    auto *global = address ? dyn_cast<GlobalVariable>(address->stripPointerCasts()) : nullptr;
    auto *data = global && global->hasInitializer()
        ? dyn_cast<ConstantDataArray>(global->getInitializer()) : nullptr;
    if (!length || !data || !data->isString()) return pattern;
    auto bytes = data->getRawDataValues();
    auto size = length->getValue().getLimitedValue();
    if (size > bytes.size()) return pattern;
    auto literal = std::make_shared<Node>(*pattern);
    literal->kind = NodeKind::Text;
    literal->text = bytes.take_front(size).str();
    return literal;
  };
  auto *declaring = best->definition.declaringType ? best->definition.declaringType : classType;
  auto loweredDefinition = best->definition;
  std::optional<unsigned> plannedArgument;
  Constant *plannedValue = nullptr;
  const auto &file = *best->definition.file;
  unsigned offset = receiver.has_value();
  auto bindFormatPlan = [&](unsigned index, const char *partType, const std::vector<Definition> &internal,
                            Type *owner, auto materialize) {
    // Only after ordinary overload resolution, substitute this private
    // stdlib ABI. The original receiver and other operands still use the
    // original call's evaluation, permissions, and lifetime checks.
    if (internal.size() != 1 || !internal.front().file->standard || internal.front().file->module != file.module)
      fail(n->span, "missing standard fmt plan executor", "E290");
    const auto &executor = *internal.front().decl;
    std::size_t standaloneTypes = 0;
    if (hasTypePack(executor) && !hasValuePack(executor)) {
      const auto fixed = executor.generics.size() - 1;
      if (fixed > d.generics.size()) fail(n->span, "incompatible standard fmt plan type pack", "E290");
      standaloneTypes = d.generics.size() - fixed;
    }
    loweredDefinition = p.specializePacks(internal.front(), d.params.size(), standaloneTypes);
    const auto &implementation = *loweredDefinition.decl;
    auto signature = best->parameters;
    auto *slice = p.slice(p.named(partType, file, n->span), true);
    signature[offset + index] = slice;
    if (implementation.unsafe != d.unsafe || implementation.readOnly != d.readOnly ||
        implementation.consumingReceiver != d.consumingReceiver ||
        p.parameters(loweredDefinition, best->substitutions, owner, best->constants) != signature ||
        p.type(implementation.type, *loweredDefinition.file, best->substitutions, best->constants) !=
        p.type(d.type, file, best->substitutions, best->constants))
      fail(n->span, "incompatible standard fmt plan executor", "E290");
    plannedArgument = index + 1;
    plannedValue = materialize(slice, n->children[*plannedArgument]->span);
  };
  auto prepareOutput = [&](unsigned index, const Ast &pattern, const std::vector<Definition> &internal,
                           Type *owner) {
    auto plan = compileOutputPattern(pattern, ArrayRef<Type *>(best->parameters).drop_front(offset + index),
                                     p.sizeTy->bits);
    bindFormatPlan(index, "OutputPart", internal, owner, [&](Type *slice, Span span) {
      return outputPlanConstant(p, slice, plan, span);
    });
  };
  if (!typeOnly && file.standard && file.package == "fmt") {
    if (classType && receiver && d.name == "field" && classType->def.decl &&
        classType->def.decl->name == "Interpolation") {
      // The enclosing interpolation block still guards the original
      // operand with ready(), then records a formatting failure locally.
      prepareOutput(0, n->children[1], p.methods(declaring, "fieldPrepared", false), declaring);
    } else if (!classType) {
      if (d.name == "scan" || d.name == "parse" || d.name == "scanFrom") {
        const bool parse = d.name == "parse";
        const bool from = d.name == "scanFrom";
        const unsigned index = parse || from ? 1 : 0;
        const bool one = d.generics.size() == 1;
        const bool targets = d.params.size() > index + 1;
        const char *executor = parse ? (one ? "parseOnePrepared" : "parseTuplePrepared")
            : from ? (targets ? "scanFromIntoPrepared" : (one ? "scanFromOnePrepared" : "scanFromTuplePrepared"))
                   : (targets ? "scanIntoPrepared" : (one ? "scanOnePrepared" : "scanTuplePrepared"));
        auto plan = compileScanPattern(staticPattern(n->children[index + 1]), d, best->substitutions);
        bindFormatPlan(index, "ScanPart", p.resolve(file, executor, n->span), nullptr,
                       [&](Type *slice, Span span) { return scanPlanConstant(p, slice, plan, span); });
      }
      if (auto index = outputPatternIndex(best->definition))
        prepareOutput(*index, staticPattern(n->children[1 + *index]),
                      p.resolve(file, d.name == "writeTo" ? "writePrepared" : d.name + "Prepared", n->span),
                      nullptr);
    }
  }
  if (queryCallables)
    for (unsigned i = 0; i < d.params.size(); ++i)
      if (const auto *generic = genericForParameter(d, i))
        for (auto bound = generic->type; bound; bound = bound->tail)
          if (bound->kind == NodeKind::TypeFunction)
            recordCallable(i, bound, p.type(bound, *best->definition.file, best->substitutions, best->constants),
                           parameterMode(d.params[i].type), true);
  if (auto *hints = p.options.editorHints; !typeOnly && hints && hints->workspace && !classType &&
      !best->definition.file->standard && !d.external && !d.exported && d.name != "main") {
    auto callee = n->children.front();
    if (callee->kind == NodeKind::Generic) callee = callee->children.front();
    if (callee->kind == NodeKind::Name || callee->kind == NodeKind::Member)
      indexSymbol(callee->span, d.nameSpan, false);
  }
  for (unsigned i = 0; i < d.params.size(); ++i) {
    const auto &param = d.params[i];
    auto *t = best->parameters[i + offset];
    // Diagnose an illegal scoped alias use before instantiating a Value
    // parameter with the callback's concrete environment type.
    validateScopedCallArgument(n->children[i + 1], t);
    if (!param.comptime) continue;
    if (t->kind != Kind::Int && t->kind != Kind::Float && t->kind != Kind::Char && t->kind != Kind::Bool)
      fail(param.span, "comptime value parameters currently require scalar types", "E290");
    auto &constant = best->constants[param.name];
    constant = p.evaluate(n->children[i + 1], lexicalFile(), t, generics, visibleConstants(), this);
    if (comparisonMiddle && i == 0) *comparisonMiddle = {constant.first, constant.second};
  }
  if (typeOnly && !d.generator && (!declaring || declaring->kind != Kind::Generator))
    return {p.type(d.type, *best->definition.file, best->substitutions, best->constants)};
  bool dynamic = declaring && declaring->kind == Kind::Interface;
  auto *entry = dynamic ? nullptr : &p.function(loweredDefinition, best->substitutions, declaring, best->constants);
  if (delegation && entry && entry->lowering) fail(n->span, "cyclic constructor delegation");
  Type *returnType = entry ? entry->result :
      p.type(d.type, *best->definition.file, best->substitutions, best->constants);
  if (typeOnly) return {returnType};
  const bool inPlace = entry ? entry->returnsInPlace : p.inPlaceReturnObject(returnType) != nullptr;
  const bool fallibleInPlace = inPlace && returnType->kind == Kind::Result;
  auto *returnedObject = fallibleInPlace ? returnType->parts[0] : returnType;
  auto *resultSlot = inPlace ? callResultSlot(n, returnedObject, fallibleInPlace) : nullptr;
  if (dynamic && !inPlace && !p.movable(returnType))
    fail(n->span, "dynamic calls cannot return this immovable type", "E290");
  if (defer && (returnType != p.voidTy || d.comptime))
    fail(n->span, "defer requires a runtime void call; handle errors within the deferred function", "E231");
  int borrowFrom = p.borrowParameter(best->definition, best->parameters, returnType, receiver.has_value());
  const bool viewResult = borrowFrom >= 0 && p.checkedViewResult(returnType);
  std::vector<std::pair<Borrow, bool>> addressArguments;
  const bool projectedResult = isStorageView(returnType) || addressWrapperPayload(returnType);
  const bool classResult = returnedObject->kind == Kind::Class && !p.hasReference(returnedObject);
  if (entry && (returnType->kind == Kind::Pointer || projectedResult || classResult))
    addressArguments.resize(best->parameters.size());
  Borrow returnOrigin{};
  bool returnTemporary = false;
  if (dynamic) {
    auto containsSelf = [&](auto &&self, const Ast &node) -> bool {
      if (!node) return false;
      if ((node->kind == NodeKind::Name || node->kind == NodeKind::TypeName) && node->text == "Self") return true;
      return self(self, node->type) ||
             std::ranges::any_of(node->children, [&](const auto &child) { return self(self, child); });
    };
    if (d.comptime || containsSelf(containsSelf, d.type) ||
        std::ranges::any_of(d.params, [&](const auto &param) { return containsSelf(containsSelf, param.type); }))
      fail(n->span, "this method requires the concrete interface implementation");
  }
  if ((d.external || d.unsafe) && !unsafeDepth) fail(n->span, "this call requires an unsafe block", "E240");
  if (evaluating && (d.generator || (declaring && declaring->kind == Kind::Generator)))
    fail(n->span, "generator factories and operations are unavailable during compile-time evaluation", "E220");
  if (evaluating && d.external)
    fail(n->span, "external calls are unavailable during compile-time evaluation", "E220");
  // Scalar Value arguments can be fully evaluated before emitting the call.
  // Avoid generating runtime arithmetic for a compile-time-only call.
  if (d.comptime && !evaluating && !receiver && !defer && !inPlace && entry &&
      llvm::all_of(llvm::enumerate(d.params), [&](const auto &item) {
        auto *t = best->parameters[item.index()];
        return parameterMode(item.value().type) == ParameterMode::Value &&
               (t->kind == Kind::Int || t->kind == Kind::Float || t->kind == Kind::Bool || t->kind == Kind::Char) &&
               staticValue(staticValue, n->children[item.index() + 1], staticNames);
      })) {
    std::vector<Constant *> values;
    for (unsigned i = 0; i < d.params.size(); ++i) {
      if (d.params[i].comptime) continue;
      auto evaluated = p.evaluate(n->children[i + 1], lexicalFile(), best->parameters[i],
                                  generics, constantsInScope, this);
      values.push_back(evaluated.second);
    }
    p.lower(*entry, true);
    auto *value = interpret(*entry->ir, values, n->span);
    return returnType == p.voidTy ? voidValue() : ValueAt{returnType, value};
  }
  std::vector<Value *> values;
  Value *callee = entry ? entry->ir : nullptr;
  const bool scopedReceiver = receiver && receiver->type->kind == Kind::Class && receiver->type->scopedBorrow;
  if (receiver) {
    checkAccess(*receiver, !d.readOnly, n->span);
    if (borrowFrom == 0) {
      returnOrigin = receiver->origin;
      // Raw address formation may assign an identity even to a whole slot.
      // Only an actual, live projection can carry this checked-view contract.
      const bool trackedRawProjection = returnOrigin.root >= 0 && returnOrigin.subposition >= 0 &&
          !returnOrigin.fields.empty() && !returnOrigin.alternatives && !returnOrigin.captures &&
          !returnOrigin.independentHeap;
      if (viewResult && returnOrigin.raw && !trackedRawProjection)
        fail(n->span, "checked readonly view requires a receiver with a proven owner", "E230");
      if (returnOrigin.root < 0) returnOrigin.root = receiver->local;
      if (returnOrigin.root >= 0 && locals[returnOrigin.root].refCapture &&
          !locals[returnOrigin.root].reference && !(viewResult && locals[returnOrigin.root].name == "self"))
        returnOrigin = {};
      returnOrigin.raw = false;
      returnTemporary = receiver->temporaryBorrow;
    }
    Value *address;
    if (scopedReceiver) {
      // Pass the physical slot for this synchronous const call only. Do not
      // construct a source-level raw pointer to a reference-bearing record.
      if (defer || receiver->local < 0 || receiver->address != locals[receiver->local].slot)
        fail(n->span, "a scoped borrow method requires a whole bound receiver and a direct call", "E230");
      requireInit(*receiver, n->span);
      address = receiver->address;
    } else {
      auto pointer = asPointer(*receiver, n->span);
      address = pointer.value;
      if (!addressArguments.empty() && best->definition.receiverPath.empty())
        addressArguments[0] = {pointer.origin, pointer.temporaryBorrow};
    }
    if (dynamic) {
      auto *table = ir.CreateExtractValue(address, 1);
      if (!d.generics.empty() || hasComptimeParameters(d)) {
        if (evaluating) fail(n->span, "generic dispatch through an interface needs a runtime receiver", "E220");
        auto *lookup = p.genericInterfaceLookup(declaring, d, best->substitutions, best->constants);
        callee = ir.CreateCall(lookup, {table});
      } else {
        const auto &methods = declaring->def.decl->members;
        auto slot = static_cast<unsigned>(&d - methods.data());
        auto *pointer = PointerType::getUnqual(p.context);
        callee = ir.CreateLoad(pointer, ir.CreateConstGEP1_32(pointer, table, slot));
      }
      address = ir.CreateExtractValue(address, 0);
    }
    auto *type = receiver->type;
    for (auto field : best->definition.receiverPath) {
      address = ir.CreateStructGEP(type->ir, address, field);
      type = type->fields[field].type;
    }
    values.push_back(address);
  }
  std::vector<int> transfers;
  const bool standardCall = !defer && best->definition.file->standard;
  const auto &package = best->definition.file->package;
  const bool swapsStorage = standardCall && package == "core" && !declaring && d.name == "swap";
  const auto *owner = declaring && declaring->kind == Kind::Class ? declaring->def.decl : nullptr;
  const bool replacesStorage = standardCall && (package == "core" || package == "opt") &&
      ((owner && d.name == "replace" && owner->name == (package == "core" ? "Exchange" : "Storage")) ||
       (!declaring && package == "opt" && d.name == "take"));
  std::array<ValueAt, 2> swappedSlots{};
  std::optional<ValueAt> replacedSlot;
  SmallVector<int, 4> borrowedArguments;
  SmallVector<int, 2> transferredBoxes;
  bool temporaryBorrow = receiver && receiver->temporaryBorrow;
  std::vector<int> deferredLoans;
  int receiverReservation = -1;
  enter();
  if (receiver && !defer && !d.consumingReceiver && p.options.auditBorrows) {
    // In the optional audit, reserve the evaluated receiver while arguments
    // are evaluated. Reads are allowed until the receiver access begins.
    auto loan = *receiver;
    if (scopedReceiver && !locals[loan.local].reference) loan.origin = {loan.local};
    else if (loan.origin.root < 0) loan.origin.root = loan.local;
    if (loan.origin.root >= 0) {
      loan.type = p.reference(loan.type, true);
      loan.temporaryBorrow = false; // The reservation ends within this full expression.
      receiverReservation = pinBorrow(loan, n->span, scopes.size() - 1);
      locals[receiverReservation].receiverReservation = true;
    }
  }
  if (defer && receiver && !d.consumingReceiver) {
    // Give the loan the defer scope only after registration succeeds. The
    // audit also checks for interfering accesses while evaluating arguments.
    auto loan = borrow(*receiver, p.reference(receiver->type, d.readOnly), n->span, false);
    validateDeferredBorrow(loan, n->span, defer->scope);
    deferredLoans.push_back(pinBorrow(loan, n->span, scopes.size() - 1));
  }
  for (unsigned i = 1; i < n->children.size(); ++i) {
    if (plannedArgument && i == *plannedArgument) {
      values.push_back(plannedValue);
      continue;
    }
    if (d.params[i - 1].comptime) continue;
    auto *t = best->parameters[i - 1 + offset];
    if (defer && scopedCallableInput(t))
      fail(n->children[i]->span, "a scoped callable parameter cannot be saved for a deferred call", "E230");
    const bool placed = (dynamic || (entry && entry->valueParametersInPlace)) && p.inPlaceValueParameter(t);
    if (dynamic && !placed && !p.movable(t))
      fail(n->children[i]->span, "this call cannot take an immovable Value argument", "E290");
    auto *retain = i == 1 ? comparisonMiddle : nullptr;
    auto value = placed ? placedValueArgument(n->children[i], t, defer, retain)
                        : argument(n->children[i], t, parameterMode(d.params[i - 1].type), retain);
    temporaryBorrow |= value.temporaryBorrow;
    if (!addressArguments.empty()) {
      if (t->kind == Kind::Reference)
        addressArguments[i - 1 + offset] = {value.origin, value.temporaryBorrow};
      else if (t->kind == Kind::Pointer || t->kind == Kind::Slice)
        addressArguments[i - 1 + offset] = {storedBorrow(value), value.temporaryBorrow};
    }
    if (!live()) {
      leave();
      return neverValue();
    }
    if (!p.scopedViewInput(t)) rejectViewEscape(value, n->children[i]->span);
    if (defer)
      if (auto saved = reserveDeferredArgument(value, n->children[i]->span, defer->scope); saved >= 0)
        deferredLoans.push_back(saved);
    auto *raw = placed ? value.address : read(value, n->span);
    if (value.movedBoxFrom >= 0) transferredBoxes.push_back(value.movedBoxFrom);
    if (swapsStorage) swappedSlots[i - 1] = {t->parts[0], nullptr, raw, true, -1, true, false, value.origin};
    if (replacesStorage && i == 1)
      replacedSlot = ValueAt{t->parts[0], nullptr, raw, true, -1, true, false, value.origin};
    if (borrowFrom == static_cast<int>(i - 1 + offset)) {
      returnOrigin = value.origin;
      returnTemporary = value.temporaryBorrow;
    }
    if (p.hasReference(t)) {
      const bool write = !p.copyable(t);
      checkAccess(value, write, n->span);
      if (write) invalidateOwnedAddresses(value);
      auto loan = borrowSlot(t, scopes.size() - 1);
      locals[loan].origin = value.origin;
      if (value.hasBorrowPayload()) {
        if (defer) deferredLoans.push_back(loan);
        borrowedArguments.push_back(loan);
      }
    }
    values.push_back(raw);
    if (p.drops(t)) {
      auto temp = bind(" <argument " + std::to_string(i) + ">", t, true,
                       placed ? nullptr : raw, n->span, {}, placed ? raw : nullptr);
      transfers.push_back(temp);
    }
  }
  if (receiver) {
    // Recheck initialization after evaluating arguments. The audit still
    // considers loans held by the arguments after releasing the reservation.
    if (receiverReservation >= 0) initialized[receiverReservation] = false;
    if (!defer) checkAccess(*receiver, !d.readOnly, n->span);
    if (!d.readOnly) {
      if (!receiver->origin.independentHeap)
        exposeBorrowContents(receiver->origin.root >= 0 ? receiver->origin.root : receiver->local);
      invalidateOwnedAddresses(*receiver);
    }
  }
  for (auto loan : borrowedArguments) recheckCallBorrow(locals[loan].origin, n->span, transferredBoxes);
  if (replacedSlot) invalidateSubpositions(*replacedSlot, n->span);
  if (swapsStorage && swappedSlots[0].address != swappedSlots[1].address) {
    auto exact = [](const Borrow &origin) {
      return origin.root >= 0 && origin.canProjectFields && !origin.alternatives && !origin.captures;
    };
    auto owned = [&](int root) {
      const auto &local = locals[root];
      return local.slot && !local.refCapture && !local.reference && !local.borrowedParameter;
    };
    const auto &left = swappedSlots[0].origin;
    const auto &right = swappedSlots[1].origin;
    // A privileged exchange can transfer Box ownership across the slots.
    // Do not use either slot's prior ownership as a later destruction proof.
    for (const auto *source : {&left, &right})
      if (source->root >= 0 && !source->independentHeap)
        initialized[source->root].ownedAllocations.reset();
    if (exact(left) && exact(right)) {
      bool distinct = left.root != right.root && owned(left.root) && owned(right.root);
      if (left.root == right.root && left.fields != right.fields) {
        auto [a, b] = std::ranges::mismatch(left.fields, right.fields);
        if (a == left.fields.end() || b == right.fields.end())
          fail(n->span, "swap requires disjoint storage positions or the same position", "E230");
        distinct = true;
      }
      if (distinct) {
        invalidateSubpositions(swappedSlots[0], n->span);
        invalidateSubpositions(swappedSlots[1], n->span);
        if (swappedSlots[0].type->kind == Kind::Pointer && left.fields.empty() && right.fields.empty()) {
          auto before = bindingOrigin(left.root);
          setBindingOrigin(left.root, bindingOrigin(right.root));
          setBindingOrigin(right.root, std::move(before));
        }
      }
    }
  }
  forgetExposedBorrowContents();
  if (!defer)
    for (auto i : transfers) setAlive(i, false);
  if (d.consumingReceiver) {
    // The temporary from evaluating (move object) owns its contents while
    // arguments run. At the actual call boundary the callee takes ownership.
    setAlive(receiver->local, false);
  }
  if (entry) p.lower(*entry, evaluating);
  if (receiver && !defer) {
    noteReceiverPointerRead(*receiver, true);
    if (entry && entry->lowered && best->definition.receiverPath.empty() &&
        !entry->entryReceiverPointerReads.empty()) {
      const auto carrier = storedBorrow(*receiver);
      if (carrier.elements)
        for (unsigned field : entry->entryReceiverPointerReads) {
          auto source = carrier.elements->find(field);
          if (source == carrier.elements->end()) continue;
          const auto &origin = source->second;
          requireSubposition(origin, n->span);
          if (origin.root >= 0 && !origin.alternatives &&
              (origin.heapAllocation < 0 || stillOwnsAllocation(origin.root, origin.heapAllocation)))
            checkRootAccess(origin.root, origin, false, n->span);
        }
    }
  }
  // Unknown, mixed, indirect and still-recursive returns keep the existing
  // conservative check. A proven pointer or storage-view result depends on its
  // actual source slot, not on unrelated materialized temporaries.
  if (entry && entry->lowered && entry->returnedAddressParameter >= 0 &&
      !addressArguments.empty()) {
    const auto &[origin, temporary] = addressArguments[entry->returnedAddressParameter];
    returnOrigin = origin;
    if (returnType->kind == Kind::Pointer || returnOrigin.root >= 0 || returnOrigin.raw ||
        returnOrigin.addressValueParameter >= 0) {
      returnOrigin.raw = true;
      if (!entry->returnedAddressFields.empty() && returnOrigin.canProjectFields && !returnOrigin.alternatives) {
        returnOrigin.fields.insert(returnOrigin.fields.end(), entry->returnedAddressFields.begin(),
                                   entry->returnedAddressFields.end());
        trackSubposition(returnOrigin);
        if (isDirectOrWrappedStorageView(returnType) ||
            returnOrigin.fields.back() == std::numeric_limits<unsigned>::max())
          returnOrigin.canProjectFields = false;
      } else if (projectedResult) {
        // The result denotes storage inside the source, not its whole slot.
        if (returnOrigin.canProjectFields && !returnOrigin.alternatives) {
          returnOrigin.fields.push_back(std::numeric_limits<unsigned>::max());
          trackSubposition(returnOrigin);
        }
        returnOrigin.canProjectFields = false;
      }
    }
    if (returnType->kind == Kind::Pointer || returnOrigin.raw) temporaryBorrow = temporary;
  }
  if (entry && entry->lowered && classResult && !entry->returnedFieldAddresses.empty()) {
    std::map<unsigned, Borrow> fields;
    bool borrowedTemporary = false;
    for (const auto &[field, source] : entry->returnedFieldAddresses) {
      auto [origin, temporary] = addressArguments.at(source.parameter);
      if (!source.projection.empty()) {
        if (!origin.canProjectFields || origin.alternatives || origin.captures) continue;
        origin.fields.insert(origin.fields.end(), source.projection.begin(), source.projection.end());
        trackSubposition(origin);
      }
      if (origin.root < 0 && origin.addressValueParameter < 0 && !temporary) continue;
      origin.raw = true;
      fields.emplace(field, std::move(origin));
      borrowedTemporary |= temporary;
    }
    if (!fields.empty())
      returnOrigin.elements = std::make_shared<const std::map<unsigned, Borrow>>(std::move(fields));
    temporaryBorrow = borrowedTemporary;
  }
  if (d.comptime && !evaluating) {
    std::vector<Constant *> constants;
    for (auto *v : values) {
      auto *constant = dyn_cast<Constant>(v);
      if (!constant) fail(n->span, "comptime function arguments must be constant", "E220");
      constants.push_back(constant);
    }
    auto *value = interpret(*entry->ir, constants, n->span);
    leave();
    return returnType == p.voidTy ? voidValue() : ValueAt{returnType, value};
  }
  CallInst *called;
  if (dynamic) {
    std::vector<llvm::Type *> parameters;
    for (auto *value : values) parameters.push_back(value->getType());
    if (resultSlot) values.push_back(resultSlot);
    called = ir.CreateCall(p.loweredFunctionType(returnType, std::move(parameters), inPlace), callee, values);
    called->setDoesNotThrow();
  } else {
    if (resultSlot) values.push_back(resultSlot);
    called = ir.CreateCall(entry->ir, values);
    called->setAttributes(entry->ir->getAttributes());
  }
  if (defer) {
    for (auto i : deferredLoans) retainDeferredLocal(i, defer->scope);
    registerDefer(called, n->span, *defer);
    // Registration now owns these arguments. For placed Value parameters
    // the action saved the address of the object, not its representation.
    for (auto i : transfers) setAlive(i, false);
    leave();
    return voidValue();
  }
  if (returnType == p.neverTy) ir.CreateUnreachable();
  leave();
  if (returnType == p.voidTy) return voidValue();
  returnOrigin.checkedView = viewResult;
  if (resultSlot)
    return trackView(finishPlacedCall(returnedObject, resultSlot, fallibleInPlace ? called : nullptr,
        temporaryBorrow && (carriesBorrow(returnedObject) || returnOrigin.elements), returnOrigin), n->span);
  return trackView({returnType, called, nullptr, false, -1, false,
                    (p.hasReference(returnType) || viewResult) ? returnTemporary || returnOrigin.root < 0
                                                              : temporaryBorrow && (carriesBorrow(returnType) || returnOrigin.elements),
                    returnOrigin}, n->span);
}

Value *Body::callResultSlot(const Ast &call, Type *object, bool fallible) {
  if (evaluating || !localConstruction || localConstruction->initializer != call.get() ||
      (localConstruction->expected && localConstruction->expected != object))
    fail(call->span, "immovable aggregate call requires a final construction slot", "E290");
  if (fallible && !localConstruction->acceptsErrorStatus)
    fail(call->span, "fallible immovable aggregate calls require postfix '!' in a final construction slot", "E290");
  return localConstruction->destination ? localConstruction->destination : slot(object, "call.result");
}

ValueAt Body::finishPlacedCall(Type *object, Value *address, Value *status,
                              bool temporaryBorrow, Borrow origin) {
  localConstruction->address = address;
  localConstruction->errorStatus = status;
  ValueAt out{object, nullptr, address, false, -1, false, temporaryBorrow, std::move(origin)};
  out.constructedInPlace = true;
  return out;
}

ValueAt Body::construct(const Ast &n, Type *t, const std::vector<Definition> &defs) {
  p.ensureSized(t, n->span);
  if (t->kind != Kind::Class) fail(n->span, "expected a class type");
  const bool pinned = !p.movable(t);
  const bool aggregate = n->kind == NodeKind::Fields || n->kind == NodeKind::Block;
  const bool direct = (pinned || aggregate) && localConstruction &&
                      localConstruction->initializer == n.get() &&
                      (!localConstruction->expected || localConstruction->expected == t);
  auto destination = [&]() -> Value * {
    if (direct && localConstruction->destination) return localConstruction->destination;
    return slot(t, "object.init");
  };
  if (pinned && !direct)
    fail(n->span, "immovable construction needs a final local binding or new", "E290");
  if (n->kind == NodeKind::Call && !defs.empty()) {
    auto *address = destination();
    auto result = invoke(n, defs, {}, ValueAt{t, nullptr, address, true}, t);
    if (!live()) return neverValue();
    if (result.type == p.voidTy) {
      if (direct) return finishPlacedCall(t, address, nullptr, false, {});
      return {t, ir.CreateLoad(t->ir, address)};
    }
    auto *error = ir.CreateExtractValue(result.value, 0);
    if (direct) {
      if (!localConstruction->acceptsErrorStatus)
        fail(n->span, "fallible immovable constructors require postfix '!' in a final construction slot", "E290");
      return finishPlacedCall(t, address, error, false, {});
    }
    auto *out = p.aggregate(Kind::Result, {t});
    // The load is performed only on successful construction.
    auto *success = block("object.ready"), *failure = block("object.failed"), *end = block("object.end");
    ir.CreateCondBr(ir.CreateICmpEQ(error, ir.getInt32(0)), success, failure);
    ir.SetInsertPoint(success);
    auto ok = wrap(out, ir.CreateLoad(t->ir, address), true);
    ir.CreateBr(end);
    ir.SetInsertPoint(failure);
    auto bad = wrap(out, error, false);
    ir.CreateBr(end);
    ir.SetInsertPoint(end);
    auto *phi = ir.CreatePHI(out->ir, 2);
    phi->addIncoming(ok.value, success);
    phi->addIncoming(bad.value, failure);
    return {out, phi};
  }
  if (n->kind == NodeKind::Call && t->fields.empty() && n->children.size() == 1) {
    // With no declared init and no fields to initialize, T() is the empty
    // initializer. Existing init overloads above keep their access checks.
    auto *empty = Constant::getNullValue(t->ir);
    if (!direct) return {t, empty};
    auto *address = destination();
    ir.CreateStore(empty, address);
    return finishPlacedCall(t, address, nullptr, false, {});
  }
  if (!aggregate)
    fail(n->span, "class has no matching constructor; declare an init taking these arguments");
  if (!p.methods(t, "init", false).empty())
    fail(n->span, "class declares init and cannot use aggregate field construction");
  const auto firstValue = n->children.size() - n->names.size();
  std::map<std::string, std::size_t> explicitValues;
  for (std::size_t i = 0; i < n->names.size(); ++i) {
    if (!explicitValues.emplace(n->names[i], i).second)
      fail(n->bindingSpans[i], "field initialized twice");
    if (std::ranges::none_of(t->fields, [&](const Field &field) { return field.decl->name == n->names[i]; }))
      fail(n->bindingSpans[i], "unknown field '" + n->names[i] + "'");
  }
  for (const auto &field : t->fields) {
    auto value = explicitValues.find(field.decl->name);
    auto span = value == explicitValues.end() ? n->span : n->bindingSpans[value->second];
    if (!field.decl->visible && owner != t) fail(span, "field '" + field.decl->name + "' is private");
    if (value == explicitValues.end() && !field.decl->body)
      fail(span, "missing initializer for field '" + field.decl->name + "'");
  }
  auto *address = destination();
  enter();
  std::vector<int> transfers;
  std::vector<int> ownedAllocations;
  std::map<unsigned, Borrow> fieldOrigins;
  bool temporaryBorrow = false;
  Borrow origin{};
  for (const auto &f : t->fields) {
    auto value = explicitValues.find(f.decl->name);
    Ast initializer = f.decl->body;
    if (value != explicitValues.end()) {
      indexField(n->bindingSpans[value->second], t, *f.decl);
      initializer = n->children[firstValue + value->second];
    }
    auto *fieldAddress = ir.CreateStructGEP(t->ir, address, f.index);
    LocalConstruction placement{initializer.get(), f.type, nullptr, fieldAddress};
    llvm::SaveAndRestore place(localConstruction, &placement);
    auto initialize = [&] {
      return f.type->kind == Kind::Reference
                 ? borrowExpression(initializer, f.type)
                 : expression(initializer, f.type);
    };
    ValueAt v;
    if (value != explicitValues.end()) {
      v = initialize();
    } else {
      // Default expressions belong to the concrete class declaration. Keep
      // lowering in the current CFG so partial construction still unwinds.
      llvm::SaveAndRestore declarationFile(defaultInitializerFile, t->def.file);
      llvm::SaveAndRestore substitutions(generics, p.classTypes(t));
      llvm::SaveAndRestore constants(defaultInitializerConstants,
                                    static_cast<const Constants *>(&t->comptimeArguments));
      llvm::SaveAndRestore localScope(firstVisibleScope, scopes.size());
      llvm::SaveAndRestore declaringClass(owner, t);
      llvm::SaveAndRestore noReceiver(consumedSelf, -1);
      llvm::SaveAndRestore safeDefault(unsafeDepth, 0u);
      v = initialize();
    }
    if (!live()) {
      leave();
      return neverValue();
    }
    rejectViewEscape(v, initializer->span);
    if (!placement.address) ir.CreateStore(read(v, initializer->span), fieldAddress);
    if (f.type->kind == Kind::Reference) {
      holdBorrow(origin, v, v.value, initializer->span);
    } else if (!p.hasReference(t) && (carriesBorrow(f.type) || f.type->kind == Kind::Class)) {
      const auto stored = storedBorrow(v);
      if (stored.raw || stored.elements) {
        temporaryBorrow |= v.temporaryBorrow;
        fieldOrigins.emplace(f.index, stored);
      }
    }
    if (v.ownedAllocations)
      ownedAllocations.insert(ownedAllocations.end(), v.ownedAllocations->begin(), v.ownedAllocations->end());
    if (p.drops(f.type))
      transfers.push_back(bind(" <field " + f.decl->name + ">", f.type, true, nullptr,
                               n->span, std::nullopt, fieldAddress));
  }
  for (auto i : transfers) setAlive(i, false);
  leave();
  if (!fieldOrigins.empty())
    origin.elements = std::make_shared<const std::map<unsigned, Borrow>>(std::move(fieldOrigins));
  if (direct) localConstruction->address = address;
  ValueAt result{t, direct ? nullptr : ir.CreateLoad(t->ir, address), direct ? address : nullptr,
                 false, -1, false, temporaryBorrow, origin};
  result.constructedInPlace = direct;
  if (!ownedAllocations.empty())
    result.ownedAllocations = std::make_shared<const std::vector<int>>(std::move(ownedAllocations));
  return result;
}

void Body::bindCapture(const Capture &capture, Value *environment, Span span) {
  auto *field = ir.CreateStructGEP(closure->ir, environment, capture.index);
  Value *address = field;
  Value *flag = nullptr;
  if (capture.reference)
    address = ir.CreateLoad(p.pointer(capture.type, !capture.writable)->ir, field);
  else
    flag = ir.CreateStructGEP(closure->ir, environment, capture.index + 1);
  int i = static_cast<int>(locals.size());
  locals.push_back({capture.name, capture.type, address, nullptr, flag, capture.reference, scopes.size() - 1,
                    capture.writable});
  scopes.back().push_back(i);
  locals.back().declaration = capture.declaration;
  locals.back().reference = capture.safeAlias;
  locals.back().fixedAlias = capture.reference;
  locals.back().lambdaCapture = capture.index;
  locals.back().callableContract = capture.callableContract;
  locals.back().callableContractUnsafe = capture.callableContractUnsafe;
  if (capture.scoped) locals.back().origin.root = i;
  initialized.push_back(true);
  (void)span;
}

ValueAt Body::lambda(const Ast &n, Type *expected, bool planOnly) {
  if (auto plan = plannedClosures.find(n.get()); plan != plannedClosures.end())
    return planOnly ? ValueAt{plan->second} : materializeClosure(n, plan->second);
  if (expected && expected->kind != Kind::Function) expected = nullptr;
  const bool hasCaptures = !n->children.empty();
  auto annotations = lambdaAnnotations(n, expected, [&](const Ast &type) { return parseType(type); });
  auto &signature = annotations.parameters;
  auto &moveParameters = annotations.moves;
  auto &ownedParameters = annotations.owned;
  auto *result = annotations.result;
  std::vector<llvm::Type *> irArgs;
  if (hasCaptures) irArgs.push_back(PointerType::getUnqual(p.context));
  for (unsigned i = 0; i < signature.size(); ++i) {
    p.ensureSized(signature[i], n->parameters[i].span);
    const auto &param = n->parameters[i];
    auto mode = param.type ? parameterMode(param.type) : signature[i]->parameterMode;
    if (std::ranges::find(moveParameters, i) != moveParameters.end()) mode = ParameterMode::Move;
    if (std::ranges::find(ownedParameters, i) != ownedParameters.end()) mode = ParameterMode::Owned;
    p.verifyValueParameter(signature[i], mode, param.span);
    irArgs.push_back(mode == ParameterMode::Value && p.inPlaceValueParameter(signature[i])
        ? PointerType::getUnqual(p.context) : p.storage(signature[i]));
  }
  auto name = "vqr.lambda." + std::to_string(p.lambdaCount++);
  Type *t = nullptr;
  std::vector<Capture> captures;
  std::vector<llvm::Type *> fields;
  std::set<std::string> names;
  if (hasCaptures) {
    for (const auto &item : n->children) {
      auto original = item->kind == NodeKind::Name ? item : item->children[0];
      int i = findLocal(original->text);
      if (i < 0) fail(item->span, "capture requires a local binding");
      if (!names.insert(original->text).second) fail(item->span, "duplicate lambda capture");
      auto &local = locals[i];
      if (scopedCallableInput(local.reference))
        fail(item->span, "a scoped callable parameter cannot be captured", "E230");
      indexSymbol(original->span, local.declaration);
      const bool reference = item->kind == NodeKind::Unary;
      if (reference && item->text != "ref" && item->text != "ref#")
        fail(item->span, "legacy closure capture; use 'ref name' or 'ref# name'", "E110");
      const bool mutableCapture = reference && item->text == "ref#";
      const bool referenceValue = p.hasReference(local.type);
      Type *safeAlias = nullptr;
      if (reference) {
        if (local.type->kind == Kind::Interface || referenceValue || carriesBorrow(local.type))
          fail(item->span, "capture requires a place without untracked or nested borrows", "E230");
        safeAlias = p.reference(local.type, !mutableCapture);
      }
      const bool scoped = reference || (referenceValue && item->kind == NodeKind::Name);
      if ((local.reference && item->kind == NodeKind::Move) ||
          (referenceValue && (!scoped || !p.copyable(local.type) || p.drops(local.type))))
        fail(item->span, "scoped closure captures require a tracked borrow", "E230");
      if (item->kind == NodeKind::Name && !p.copyable(local.type))
        fail(item->span, "copy capture requires a Copyable value; use 'move name' or 'ref name'", "E230");
      if (!reference && !p.movable(local.type))
        fail(item->span, "immovable values require a reference capture", "E290");
      const bool writable = reference ? mutableCapture : local.writable && !scoped;
      captures.push_back({original->text, local.type, reference, writable,
                          static_cast<unsigned>(fields.size()), local.declaration, safeAlias, scoped,
                          local.callableContract, local.callableContractUnsafe});
      fields.push_back(p.storage(reference ? p.pointer(local.type, !writable) : local.type));
      fields.push_back(p.boolTy->ir);
    }
    t = p.add(Kind::Closure, StructType::get(p.context, fields), name);
    t->captures = captures;
    t->scopedBorrow = std::ranges::any_of(captures, &Capture::scoped);
    if (t->scopedBorrow) {
      // Owned captures may coexist with loans, but untracked pointers and
      // views cannot establish an independent lifetime just by being copied.
      std::set<Type *> visited;
      auto containsBorrow = [&](auto &&self, Type *type) -> bool {
        if (p.hasReference(type) || type->kind == Kind::Pointer || type->kind == Kind::View ||
            type->kind == Kind::Slice || type->kind == Kind::Interface ||
            type->kind == Kind::RawStorage || type->kind == Kind::Allocation)
          return true;
        if (!visited.insert(type).second) return false;
        auto part = [&](Type *component) { return self(self, component); };
        if (type->kind == Kind::Closure)
          return std::ranges::any_of(type->captures, [&](const Capture &capture) {
            return capture.reference || part(capture.type);
          });
        if (type->kind == Kind::Class || type->kind == Kind::Enum) {
          p.ensureSized(type, n->span);
          if (type->kind == Kind::Class)
            return std::ranges::any_of(type->fields, [&](const Field &field) { return part(field.type); });
          return std::ranges::any_of(type->variants, [&](const Variant &variant) {
            return std::ranges::any_of(variant.fields, part);
          });
        }
        if (type->kind == Kind::Box || type->kind == Kind::Optional || type->kind == Kind::Result ||
            type->kind == Kind::Array || type->kind == Kind::Tuple)
          return std::ranges::any_of(type->parts, part);
        return false;
      };
      for (const auto &capture : captures)
        if (!capture.scoped && containsBorrow(containsBorrow, capture.type))
          fail(n->span, "owned captures in a scoped closure cannot carry untracked borrows", "E230");
    }
  }
  for (const auto &param : n->parameters)
    if (!names.insert(param.name).second)
      fail(param.span, "parameter conflicts with another parameter or capture");
  bool inPlace = false;
  if (result) {
    p.ensureSized(result, n->span);
    inPlace = p.inPlaceReturnObject(result) != nullptr;
    if (!inPlace && !p.movable(result)) fail(n->span, "lambdas cannot return this immovable type", "E290");
  }
  auto *function = Function::Create(p.loweredFunctionType(result ? result : p.voidTy, irArgs, inPlace),
                                    GlobalValue::InternalLinkage, name, *p.module);
  function->setDoesNotThrow();
  Body body(p, lexicalFile(), function, result, generics, evaluating);
  body.functionName = functionName.empty() ? "lambda" : functionName + " (lambda)";
  body.closure = t;
  if (inPlace) {
    body.returnDestination = function->getArg(function->arg_size() - 1);
    body.returnDestination->setName("result.destination");
  }
  if (hasCaptures)
    for (const auto &c : captures)
      body.bindCapture(c, function->getArg(0), n->span);
  std::vector<int> parameterLocals;
  unsigned arg = hasCaptures ? 1 : 0;
  for (unsigned i = 0; i < n->parameters.size(); ++i) {
    const auto &param = n->parameters[i];
    auto *value = function->getArg(arg++);
    value->setName(param.name);
    const bool placed = std::ranges::find(moveParameters, i) == moveParameters.end() &&
                        std::ranges::find(ownedParameters, i) == ownedParameters.end() &&
                        p.inPlaceValueParameter(signature[i]);
    auto id = body.bind(param.name, signature[i], true, placed ? nullptr : value, param.span,
                        {}, placed ? value : nullptr);
    body.indexLocal(id, param.span);
    parameterLocals.push_back(id);
    const bool movedClosure = signature[i]->kind == Kind::Closure &&
                              (std::ranges::find(moveParameters, i) != moveParameters.end() ||
                               std::ranges::find(ownedParameters, i) != ownedParameters.end());
    if (p.hasReference(signature[i]) && !movedClosure) body.locals[id].origin.root = id;
    body.locals[id].borrowedParameter = signature[i]->kind == Kind::Reference;
    body.locals[id].origin.checkedView = p.scopedViewInput(signature[i]);
  }
  auto source = result ? p.functionBorrow(signature, result, expected ? expected->count : 0, n->span) : 0;
  body.checkedViewReturn = source && p.checkedViewResult(result);
  if (source) body.returnRoot = parameterLocals[source - 1];
  auto returned = !inPlace ? body.expression(n->tail, result)
      : n->tail->kind == NodeKind::Block && n->tail->text != "{}"
          ? body.sequence(n->tail, result, false, true)
          : body.returnExpression(n->tail);
  if (!result) {
    result = returned.type == p.neverTy ? p.voidTy : returned.type;
    if (!p.movable(result)) fail(n->span, "immovable lambda returns require an explicit or contextual result type", "E290");
    if (result != p.voidTy) {
      auto *typed = Function::Create(FunctionType::get(result->ir, irArgs, false),
                                     GlobalValue::InternalLinkage, name + ".typed", *p.module);
      typed->setDoesNotThrow();
      for (unsigned i = 0; i < function->arg_size(); ++i)
        function->getArg(i)->replaceAllUsesWith(typed->getArg(i));
      typed->splice(typed->begin(), function);
      body.fn = typed;
      function->eraseFromParent();
      function = typed;
    }
    body.result = result;
    source = p.functionBorrow(signature, result, 0, n->span);
    if (source) body.returnRoot = parameterLocals[source - 1];
  }
  if (body.live()) body.emitReturn(returned, n->span);
  signature.push_back(result);
  if (!hasCaptures) return {p.aggregate(Kind::Function, signature, source, false, std::move(moveParameters),
                                        false, std::move(ownedParameters)), function};
  t->count = source;
  t->callable = signature;
  t->moveParameters = std::move(moveParameters);
  t->ownedParameters = std::move(ownedParameters);
  t->callEntry = function;
  if (planOnly) {
    plannedClosures.emplace(n.get(), t);
    return {t};
  }
  return materializeClosure(n, t);
}

ValueAt Body::materializeClosure(const Ast &n, Type *t) {
  Value *environment = Constant::getNullValue(t->ir);
  enter();
  std::vector<int> transfers;
  std::vector<CapturedLoan> capturedLoans;
  for (unsigned i = 0; i < t->captures.size(); ++i) {
    const auto &capture = t->captures[i];
    const auto &item = n->children[i];
    auto v = capture.reference
                 ? borrow(this->name(item->children.front()), capture.safeAlias, item->span, false)
                 : expression(item);
    if (!live()) {
      leave();
      return neverValue();
    }
    rejectViewEscape(v, n->children[i]->span);
    auto *stored = read(v, n->span);
    if (capture.scoped) holdCaptureBorrow(capturedLoans, v, capture.index, item->span);
    if (p.drops(v.type))
      transfers.push_back(bind(" <capture " + std::to_string(i) + ">", v.type, true, stored, n->span));
    environment = ir.CreateInsertValue(environment, stored, capture.index);
    environment = ir.CreateInsertValue(environment, ir.getTrue(), capture.index + 1);
  }
  for (int i : transfers)
    setAlive(i, false);
  leave();
  return {t, environment, nullptr, false, -1, false, false, captureBorrow(std::move(capturedLoans))};
}

ValueAt Body::allocate(const Ast &n) {
  if (auto expanded = expandPackArguments(n)) return allocate(expanded);
  if (evaluating) fail(n->span, "heap allocation is unavailable during compile-time evaluation", "E220");
  if (!n->tail && !p.heapAvailable()) fail(n->span, "target has no default Box allocator", "E290");
  auto *t = parseType(n->type);
  p.ensureSized(t, n->span);
  if (t == p.neverTy) fail(n->span, "never cannot be allocated");
  auto *box = p.box(t);
  auto *resultType = p.aggregate(Kind::Result, {box});
  auto *ptr = PointerType::getUnqual(p.context);
  Value *context = Constant::getNullValue(p.allocationContext->ir);
  Value *storage = nullptr;
  Value *error = ir.getInt32(0xfffffffc);
  if (n->tail) {
    // A custom Box stores the allocator address, not an owning or
    // lifetime-tracked loan. The caller must guarantee the allocator
    // stays stable and valid until the Box's storage is released.
    if (!unsafeDepth) fail(n->tail->span, "custom Box allocator requires unsafe", "E240");
    auto placed = expression(n->tail);
    if (!live()) return neverValue();
    if (placed.type->kind == Kind::Box)
      fail(n->tail->span, "using a boxed allocator requires explicit dereference", "E230");
    if (placed.type->kind == Kind::Pointer)
      fail(n->tail->span, "using a raw pointer allocator requires explicit dereference", "E230");
    auto *owner = placed.type;
    auto allocatorInterface = [](Type *candidate) {
      return candidate->kind == Kind::Interface && candidate->def.file->standard &&
             candidate->def.file->package == "mem" && candidate->def.decl->name == "Allocator";
    };
    Type *allocator = nullptr;
    if (allocatorInterface(owner)) {
      allocator = owner;
    } else if (owner->kind == Kind::Class) {
      p.ensureSized(owner, n->span);
      for (const auto &[interface, _] : owner->conformances)
        if (allocatorInterface(interface)) {
          allocator = interface;
          break;
        }
    }
    if (!allocator) fail(n->tail->span, "new requires an allocator implementing mem.Allocator");
    if (!placed.address) fail(n->tail->span, "allocator must be a live storage location");
    placed = asPointer(placed, n->tail->span);
    auto view = coerce(placed, p.pointer(allocator, false), n->tail->span);
    auto *address = read(view, n->tail->span);
    auto [layoutType, layout] = p.boxLayout(t, allocator);
    enter();
    std::string argument = " <allocation layout>";
    bindConstant(argument, layoutType, layout, n->span);
    auto value = std::make_shared<Node>();
    value->kind = NodeKind::Name;
    value->span = n->span;
    value->text = argument;
    auto call = std::make_shared<Node>();
    call->kind = NodeKind::Call;
    call->span = n->span;
    call->children = {nullptr, value};
    auto allocation = invoke(call, p.methods(allocator, "alloc", false), {},
                             ValueAt{allocator, nullptr, address, true, -1, true}, allocator);
    leave();
    auto *result = read(allocation, n->span);
    auto *status = ir.CreateExtractValue(result, 0);
    auto *optional = ir.CreateExtractValue(result, 1);
    auto *ok = ir.CreateIsNull(status);
    auto *some = ir.CreateSelect(ok, ir.CreateExtractValue(optional, 0), ir.getFalse());
    storage = ir.CreateSelect(some, ir.CreateExtractValue(optional, 1), ConstantPointerNull::get(ptr));
    error = ir.CreateSelect(ok, error, status);
    context = ir.CreateInsertValue(context, ir.CreateExtractValue(address, 0), 0);
    context = ir.CreateInsertValue(context, ir.CreateExtractValue(address, 1), 1);
    context = ir.CreateInsertValue(context, p.boxRelease(t, allocator), 2);
  } else {
    const auto &layout = p.module->getDataLayout();
    auto align = std::max<std::uint64_t>(p.pointerBits() / 8, layout.getABITypeAlign(p.storage(t)).value());
    auto size = layout.getTypeAllocSize(p.storage(t)).getFixedValue();
    size = std::max(align, ((size + align - 1) / align) * align);
    auto sizeConstant = [&](std::uint64_t value) { return ConstantInt::get(p.sizeTy->ir, value); };
    storage = allocateAligned(sizeConstant(align), sizeConstant(size));
  }
  auto *rawBox = ir.CreateInsertValue(PoisonValue::get(box->ir), storage, 0);
  rawBox = ir.CreateInsertValue(rawBox, context, 1);
  auto *initialBlock = ir.GetInsertBlock(), *allocated = block("heap.allocated"), *end = block("heap.end");
  auto failure = wrap(resultType, error, false);
  auto initial = initialized;
  ir.CreateCondBr(ir.CreateIsNotNull(storage), allocated, end);
  ir.SetInsertPoint(allocated);
  enter();
  auto *allocationType = p.canonical.contains("<allocation>") ? p.canonical.at("<allocation>")
                                                              : p.add(Kind::Allocation, box->ir, "<allocation>");
  auto raw = bind(" <allocation>", allocationType, true, rawBox, n->span);
  ValueAt constructor = voidValue();
  if (t->kind == Kind::Class) {
    auto methods = p.methods(t, "init", false);
    auto call = std::make_shared<Node>(*n);
    call->kind = NodeKind::Call;
    call->children.insert(call->children.begin(), nullptr);
    constructor = invoke(call, methods, {}, ValueAt{t, nullptr, storage, true}, t);
  } else {
    if (n->children.size() != 1) fail(n->span, "new with a non-class type takes one initializer");
    auto value = expression(n->children[0], t);
    rejectViewEscape(value, n->span);
    if (live() && t != p.voidTy) ir.CreateStore(read(value, n->span), storage);
  }
  std::vector<std::pair<Value *, BasicBlock *>> edges{{failure.value, initialBlock}};
  std::vector<BindingStates> states{initial};
  if (live()) {
    if (constructor.type->kind == Kind::Result) {
      auto *err = ir.CreateExtractValue(constructor.value, 0);
      auto *made = block("heap.initialized"), *failed = block("heap.failed");
      ir.CreateCondBr(ir.CreateICmpEQ(err, ir.getInt32(0)), made, failed);
      ir.SetInsertPoint(failed);
      dropLocal(raw);
      auto returned = wrap(resultType, err, false);
      edges.emplace_back(returned.value, ir.GetInsertBlock());
      ir.CreateBr(end);
      ir.SetInsertPoint(made);
    }
    setAlive(raw, false);
    states.push_back(initialized);
    leave();
    auto success = wrap(resultType, rawBox, true);
    edges.emplace_back(success.value, ir.GetInsertBlock());
    ir.CreateBr(end);
  } else
    leave();
  ir.SetInsertPoint(end);
  merge(states, initial.size());
  auto *phi = ir.CreatePHI(resultType->ir, edges.size());
  for (auto [value, block] : edges)
    phi->addIncoming(value, block);
  return {resultType, phi};
}

ValueAt Body::call(const Ast &n, Type *expected, DeferRegistration *defer) {
  if (auto expanded = expandPackArguments(n)) {
    if (localConstruction && localConstruction->initializer == n.get()) {
      llvm::SaveAndRestore initializer(localConstruction->initializer, static_cast<const Node *>(expanded.get()));
      return call(expanded, expected, defer);
    }
    return call(expanded, expected, defer);
  }
  auto callee = n->children[0];
  std::vector<Ast> types;
  if (callee->kind == NodeKind::Generic) {
    types.assign(callee->children.begin() + 1, callee->children.end());
    callee = callee->children[0];
  }
  auto key = path(callee);
  auto dot = key.find('.');
  auto first = key.substr(0, dot);
  if (!key.empty() && findLocal(first) < 0) {
    if (owner && owner->kind == Kind::Class && key == "Self") {
      rejectWritableMarker(n);
      if (!types.empty()) fail(n->span, "Self construction does not take type arguments", "E201");
      return construct(n, owner, p.methods(owner, "init", false));
    }
    if (owner && dot == key.npos && findLocal("self") >= 0) {
      auto ms = p.methods(owner, key, false);
      if (!ms.empty()) {
        auto self = std::make_shared<Node>();
        self->kind = NodeKind::Name;
        self->text = "self";
        self->span = n->span;
        auto v = name(self);
        if (v.type == owner)
          return invoke(n, ms, types, v, owner, false, defer);
        // The hidden ABI pointer is not an unproven source-language pointer.
        // A checked method called on this receiver borrows the enclosing self.
        auto origin = v.origin;
        origin.raw = false;
        return invoke(n, ms, types,
                      ValueAt{owner, nullptr, read(v, n->span), !v.type->readOnly, -1, true, false, origin},
                      owner, false, defer);
      }
    }
    if (p.isCoreTuple(lexicalFile(), key)) {
      rejectWritableMarker(n);
      if (defer) fail(n->span, "tuple construction cannot be deferred", "E230");
      if (n->children.size() < 2) fail(n->span, "core.Tuple requires at least one element", "E201");
      if (!types.empty() && types.size() + 1 != n->children.size())
        fail(n->span, "tuple constructor argument arity mismatch", "E201");
      auto tuple = std::make_shared<Node>(*n);
      tuple->kind = NodeKind::Tuple;
      tuple->text.clear();
      tuple->children.erase(tuple->children.begin());
      for (const auto &item : tuple->children)
        if (!argumentModeMatches(item, ParameterMode::Value)) rejectArgumentMode(item);
      auto *target = types.empty() ? expected
          : p.named(key, lexicalFile(), n->span, generics, types, visibleConstants());
      if (localConstruction && localConstruction->initializer == n.get()) {
        llvm::SaveAndRestore initializer(localConstruction->initializer, static_cast<const Node *>(tuple.get()));
        return expression(tuple, target);
      }
      return expression(tuple, target);
    }
    auto ds = p.resolve(lexicalFile(), key, n->span);
    if (!ds.empty()) {
      auto *d = ds.front().decl;
      if (d->kind == DeclKind::Function) {
        rejectWritableMarker(n);
        if (ds.front().file->standard && ds.front().file->package == "debug" && d->name == "sourceLocation") {
          if (!types.empty() || n->children.size() != 1 || defer)
            fail(n->span, "sourceLocation requires a direct call with no arguments", "E202");
          auto start = callee;
          while (start->kind == NodeKind::Member) start = start->children.front();
          return sourceLocation(p.type(d->type, *ds.front().file), start->span);
        }
        if (ds.size() == 1 && ds.front().file->standard && ds.front().file->package == "io" &&
            d->name == "println" && d->generics.size() == 1 && d->params.size() == 1) {
          if (defer) fail(n->span, "defer requires a void call; wrap the I/O and handle its result", "E231");
          return builtin("io.println", n, types, expected);
        }
        return invoke(n, ds, types, std::nullopt, nullptr, false, defer);
      }
      if (d->kind == DeclKind::Class || d->kind == DeclKind::Alias) {
        rejectWritableMarker(n);
        auto *t = d->kind == DeclKind::Class && types.empty() && !d->generics.empty()
            ? inferClassConstruction(n, ds.front(), expected, true)
            : p.named(key, lexicalFile(), n->span, generics, types, visibleConstants(), callee->span);
        if (t->kind == Kind::Class) {
          if (defer) fail(n->span, "class construction cannot be deferred", "E231");
          if (types.empty() && d->kind == DeclKind::Class && !d->generics.empty() &&
              p.options.editorHints && p.options.editorHints->workspace && !ds.front().file->standard)
            indexSymbol(callee->span, d->nameSpan, false);
          return construct(n, t, p.methods(t, "init", false));
        }
        if (n->children.size() != 2) fail(n->span, "conversion requires one value");
        return castNumber(t, n->children[1], n->span);
      }
    }
    const std::set<std::string_view> intrinsics{"some", "ok", "volatileLoad", "volatileStore", "panic"};
    if (dot == key.npos &&
        (intrinsics.contains(key) || explicitConversionResult(key) != ExplicitConversionResult::None)) {
      rejectWritableMarker(n);
      if (defer) fail(n->span, "intrinsics cannot be deferred directly", "E290");
      return builtin(key, n, types, expected);
    }
    if (dot == key.npos && key.starts_with("__vqr_")) {
      rejectWritableMarker(n);
      if (!lexicalFile().standard) fail(n->span, "intrinsic is private to the Vaqrin standard library");
      if (key == "__vqr_println") {
        requireNoBuiltinTypeArguments(n, types);
        if (defer) fail(n->span, "defer requires a void call; wrap the I/O and handle its result", "E231");
        return builtin("io.println", n, {}, expected);
      }
      return standardIntrinsic(key, n, types);
    }
    if (dot == key.npos &&
        (key == "usize" || key == "isize" || key == "f32" || key == "f64" ||
         (key.size() > 1 && (key[0] == 'i' || key[0] == 'u') && key[1] >= '0' && key[1] <= '9') ||
         generics.contains(key))) {
      rejectWritableMarker(n);
      if (n->children.size() != 2 || !types.empty()) fail(n->span, "conversion requires one value");
      return castNumber(p.named(key, lexicalFile(), n->span, generics), n->children[1], n->span);
    }
  }
  if (callee->kind == NodeKind::Member) {
    auto base = callee->children[0];
    if ((key == "Box.intoRaw" || key == "Box.intoRawParts") && findLocal("Box") < 0 &&
        p.resolve(lexicalFile(), "Box", n->span).empty()) {
      rejectWritableMarker(n);
      if (n->children.size() != 2) fail(n->span, "Box raw conversion takes one Box value");
      auto box = expression(n->children[1]);
      if (!live()) return neverValue();
      if (box.type->kind != Kind::Box) fail(n->span, "Box raw conversion takes one Box value");
      auto *value = read(box, n->span);
      auto *pointer = p.pointer(box.type->parts[0], false);
      auto *address = ir.CreateExtractValue(value, 0);
      auto *context = ir.CreateExtractValue(value, 1);
      if (key == "Box.intoRaw") {
        guard(ir, ir.CreateIsNull(ir.CreateExtractValue(context, 2)));
        return {pointer, address};
      }
      auto *parts = p.aggregate(Kind::Tuple, {pointer, p.allocationContext});
      auto *out = ir.CreateInsertValue(PoisonValue::get(parts->ir), address, 0);
      return {parts, ir.CreateInsertValue(out, context, 1)};
    }
    if (base->kind == NodeKind::Generic && path(base->children[0]) == "Box" &&
        (callee->text == "fromRaw" || callee->text == "fromRawParts") &&
        findLocal("Box") < 0 && p.resolve(lexicalFile(), "Box", n->span).empty()) {
      rejectWritableMarker(n);
      bool withContext = callee->text == "fromRawParts";
      if (!unsafeDepth) fail(n->span, "Box reconstruction requires an unsafe block", "E240");
      if (base->children.size() != 2 || n->children.size() != (withContext ? 3u : 2u))
        fail(n->span, "invalid Box reconstruction arguments");
      if (!withContext && !p.heapAvailable()) fail(n->span, "target has no default Box allocator", "E290");
      auto *element = parseType(base->children[1]);
      p.ensureSized(element, n->span);
      auto *box = p.box(element);
      auto input = expression(n->children[1], p.pointer(element, false));
      if (!live()) return neverValue();
      auto *address = read(input, n->span);
      Value *context = Constant::getNullValue(p.allocationContext->ir);
      if (withContext) {
        auto owner = expression(n->children[2], p.allocationContext);
        if (!live()) return neverValue();
        context = read(owner, n->span);
      }
      auto *value = ir.CreateInsertValue(PoisonValue::get(box->ir), address, 0);
      return {box, ir.CreateInsertValue(value, context, 1)};
    }
    auto target = base->kind == NodeKind::Generic ? base->children[0] : base;
    auto basePath = path(target);
    if (target == base && findLocal(basePath) < 0 && generics.contains(basePath)) {
      auto *type = generics.at(basePath);
      p.ensureSized(type, n->span);
      if (type->kind == Kind::Class)
        return invoke(n, p.methods(type, callee->text, true), types, std::nullopt, type, false, defer);
    }
    auto ds = basePath.empty() || findLocal(basePath.substr(0, basePath.find('.'))) >= 0
                  ? std::vector<Definition>{}
                  : p.resolve(lexicalFile(), basePath, n->span);
    if (ds.size() == 1 && (ds[0].decl->kind == DeclKind::Class || ds[0].decl->kind == DeclKind::Enum ||
                           ds[0].decl->kind == DeclKind::Alias)) {
      rejectWritableMarker(n);
      std::vector<Ast> args;
      if (target != base) args.assign(base->children.begin() + 1, base->children.end());
      auto *t = p.named(basePath, lexicalFile(), n->span, generics, args, visibleConstants(), target->span);
      p.ensureSized(t, n->span);
      if (t->kind == Kind::Class) return invoke(n, p.methods(t, callee->text, true), types, std::nullopt, t, false, defer);
      if (t->kind != Kind::Enum) fail(n->span, "associated functions require a class or enum type");
      if (callee->text == "fromInt" && n->children.size() == 2 &&
          std::ranges::all_of(t->variants, [](const auto &v) { return v.fields.empty(); })) {
        auto x = expression(n->children[1]);
        if (!live()) return neverValue();
        if (x.type->kind != Kind::Int) fail(n->span, "fromInt requires an integer");
        auto *raw = read(x, n->span);
        auto *wide = ir.getIntNTy(std::max(t->bits, x.type->bits) + 1);
        raw = ir.CreateIntCast(raw, wide, x.type->sign);
        auto *optional = p.aggregate(Kind::Optional, {t});
        Value *out = Constant::getNullValue(optional->ir);
        for (const auto &v : t->variants) {
          auto *tag = ConstantInt::get(p.context, v.tag);
          auto *extended = ir.CreateIntCast(tag, wide, t->sign);
          auto *item = ir.CreateInsertValue(Constant::getNullValue(t->ir), tag, 0);
          out = ir.CreateSelect(ir.CreateICmpEQ(raw, extended), wrap(optional, item, true).value, out);
        }
        return {optional, out};
      }
      auto variant = std::ranges::find(t->variants, callee->text, &Variant::name);
      if (variant == t->variants.end() || variant->fields.size() + 1 != n->children.size())
        fail(n->span, "enum member or payload arity mismatch");
      enter();
      Value *value =
          ir.CreateInsertValue(Constant::getNullValue(t->ir), ConstantInt::get(p.context, variant->tag), 0);
      std::vector<int> transfers;
      Borrow origin{};
      std::map<unsigned, Borrow> fieldOrigins;
      bool temporaryBorrow = false;
      for (unsigned i = 0; i < variant->fields.size(); ++i) {
        const auto &syntax = n->children[i + 1];
        auto *field = variant->fields[i];
        auto v = field->kind == Kind::Reference
                     ? borrowExpression(syntax, field)
                     : expression(syntax, field);
        if (!live()) {
          leave();
          return neverValue();
        }
        rejectViewEscape(v, syntax->span);
        auto *raw = read(v, n->span);
        if (field->kind == Kind::Reference) {
          holdBorrow(origin, v, raw, syntax->span);
        } else if (!p.hasReference(t) && (carriesBorrow(field) || field->kind == Kind::Class)) {
          const auto stored = storedBorrow(v);
          if (stored.raw || stored.elements) fieldOrigins.emplace(variant->offset + i, stored);
          temporaryBorrow |= v.temporaryBorrow;
        }
        if (p.drops(v.type))
          transfers.push_back(bind(" <payload " + std::to_string(i) + ">", v.type, true, raw, n->span));
        value = ir.CreateInsertValue(value, raw, variant->offset + i);
      }
      for (auto i : transfers)
        setAlive(i, false);
      leave();
      if (!fieldOrigins.empty())
        origin.elements = std::make_shared<const std::map<unsigned, Borrow>>(std::move(fieldOrigins));
      return {t, value, nullptr, false, -1, false, temporaryBorrow, origin, t->scopedBorrow && origin.root < 0};
    }
    auto v = [&] {
      llvm::SaveAndRestore access(writablePath, n->text == "#" ? static_cast<const Node *>(base.get()) : nullptr);
      // Like field selection, look through an active wrapper in place.
      // A method receiver is a place; it does not copy the wrapped Box.
      llvm::SaveAndRestore positions(positionContext, true);
      return expression(base);
    }();
    if (!live()) return neverValue();
    auto member = callee->text;
    const bool pointerOffset = member == "offset" && n->children.size() == 2 && types.empty();
    v = dotReceiver(v, member, callee->span, pointerOffset);
    // Resolve a residual handle before checking receiver permissions: adding
    // '#' cannot turn a second implicit dereference into a valid member.
    if ((v.type->kind == Kind::Pointer && !pointerOffset) ||
        (v.type->kind == Kind::Box && !ownBoxMember(v.type, member)))
      fail(callee->span, "no method '" + member + "' on this pointer or Box; only one layer is dereferenced", "E230");
    if (n->text == "#" && v.type->kind != Kind::Class && v.type->kind != Kind::Interface &&
        v.type->kind != Kind::Generator)
      rejectWritableMarker(n);
    if (v.type->kind == Kind::Box && member == "intoInner" && n->children.size() == 1 && types.empty()) {
      if (v.borrowed)
        fail(n->span, "Box.intoInner consumes its receiver; use '(move box).intoInner()' on a named Box", "E230");
      auto *inner = v.type->parts[0];
      if (!p.movable(inner)) fail(n->span, "Box.intoInner requires a movable payload", "E230");
      auto *box = read(v, n->span, false);
      auto *address = ir.CreateExtractValue(box, 0);
      auto *value = inner == p.voidTy ? nullptr : ir.CreateLoad(p.storage(inner), address);
      releaseBox(address, ir.CreateExtractValue(box, 1));
      if (v.ownedAllocations)
        for (int allocation : *v.ownedAllocations)
          initialized[allocation].life = BindingState::Life::Invalidated;
      return value ? ValueAt{inner, value} : voidValue();
    }
    if (v.type->kind == Kind::Box && member == "asPtr" && n->children.size() == 1 && types.empty()) {
      if (!v.borrowed) fail(n->span, "bind the Box before taking a pointer to its contents", "E290");
      return asPointer(dereference(v, n->span), n->span);
    }
    if ((v.type->kind == Kind::Optional || v.type->kind == Kind::Result) &&
        (member == "unwrap" || member == "expect")) {
      requireNoBuiltinTypeArguments(n, types);
      if (defer) fail(n->span, "wrapper extraction cannot be deferred", "E231");
      const bool expect = member == "expect";
      if (n->children.size() != (expect ? 2u : 1u))
        fail(n->span, "wrong number of arguments to " + member, "E202");
      Value *message = nullptr;
      ValueAt messageValue{};
      int receiverTemporary = -1;
      if (expect) {
        const auto &argument = n->children[1];
        if (!argumentModeMatches(argument, ParameterMode::Value)) rejectArgumentMode(argument);
        // If evaluation of the message propagates, an already acquired
        // receiver must be cleaned up by the normal expression scope.
        if (!v.borrowed && p.drops(v.type)) {
          receiverTemporary = bind(" <expect receiver " + std::to_string(locals.size()) + ">",
                                   v.type, true, read(v, n->span, false), n->span);
          initialized[receiverTemporary].ownedAllocations = v.ownedAllocations;
        }
        messageValue = expression(argument);
        if (!live()) return neverValue();
        if (messageValue.type != p.viewTy && messageValue.type != p.textTy)
          fail(argument->span, "expect requires a str or string text message", "E230");
        message = read(messageValue, argument->span, false);
      }
      auto *status = ir.CreateExtractValue(read(v, n->span, false), 0);
      const bool result = v.type->kind == Kind::Result;
      checkUnwrap(result ? ir.CreateICmpEQ(status, ir.getInt32(0)) : status, callee->span,
                  result ? status : nullptr, message);
      if (expect) {
        disposeTemporary(messageValue, n->children[1]->span);
        if (receiverTemporary >= 0) setAlive(receiverTemporary, false);
      }
      if (v.type->parts[0] == p.voidTy) return voidValue();
      auto out = payload(v, 1, v.type->parts[0]);
      ValueAt extracted{out.type, read(out, n->span), nullptr, false, -1, false,
                        out.temporaryBorrow, out.origin};
      if (!v.borrowed) extracted.ownedAllocations = v.ownedAllocations;
      return extracted;
    }
    if ((v.type == p.textTy || v.type == p.viewTy || v.type->kind == Kind::Slice ||
         v.type->kind == Kind::Array) &&
        (member == "len" || member == "byteLen") && n->children.size() == 1) {
      requireNoBuiltinTypeArguments(n, types);
      if ((member == "byteLen") != (v.type == p.textTy || v.type == p.viewTy))
        fail(n->span, "method is unavailable for this receiver");
      Value *length = v.type->kind == Kind::Array ? ConstantInt::get(p.sizeTy->ir, v.type->count)
                                                  : ir.CreateExtractValue(read(v, n->span, false), 1);
      disposeTemporary(v, n->span);
      return {p.sizeTy, length};
    }
    if ((v.type == p.viewTy || v.type == p.textTy) && member == "asBytes" && n->children.size() == 1) {
      requireNoBuiltinTypeArguments(n, types);
      return trackView({p.slice(p.integer(8, false), true), textView(v, n->span), nullptr, false, -1, false,
                        v.temporaryBorrow, textViewOrigin(v)}, n->span);
    }
    if (v.type->kind == Kind::Pointer && pointerOffset) {
      rejectWritableMarker(n);
      if (!unsafeDepth) fail(n->span, "pointer offset requires an unsafe block", "E240");
      if (!v.type->ir->isPointerTy()) fail(n->span, "interface views do not support pointer arithmetic");
      auto *address = read(v, n->span);
      auto amount = expression(n->children[1],
                               mathInteger(n->children[1]) ? p.integer(p.pointerBits(), true) : nullptr);
      if (!live()) return neverValue();
      if (amount.type->kind != Kind::Int || amount.type->bits > p.pointerBits())
        fail(n->span, "pointer offset requires an address-width integer");
      auto *index =
          ir.CreateIntCast(read(amount, n->span), p.integer(p.pointerBits(), true)->ir, amount.type->sign);
      return {v.type, ir.CreateGEP(p.storage(v.type->parts[0]), address, index)};
    }
    if (ownBoxMember(v.type, member))
      fail(n->span, "invalid arguments or generic parameters for handle method '" + member + "'", "E230");
    if (v.type->kind != Kind::Class && v.type->kind != Kind::Interface && v.type->kind != Kind::Generator)
      fail(n->span, "unknown method '" + member + "'");
    if (v.type->kind == Kind::Class) p.ensureSized(v.type, n->span);
    requireInit(v, n->span);
    if (member == "init" || member == "deinit")
      fail(n->span, "lifecycle method cannot be called explicitly");
    if (!v.address) {
      auto local = bind(" <receiver " + std::to_string(locals.size()) + ">", v.type, true,
                        read(v, n->span), n->span, temporaryScope);
      auto r = invoke(n, p.methods(v.type, member, false), types,
                      ValueAt{v.type, nullptr, locals[local].slot, true, local, true, true}, v.type, false, defer);
      r.temporaryBorrow = carriesBorrow(r.type);
      return r;
    }
    return invoke(n, p.methods(v.type, member, false), types, v, v.type, false, defer);
  }
  const int calleeLocal = callee->kind == NodeKind::Name ? findLocal(callee->text) : -1;
  const bool scopedParameter = calleeLocal >= 0 && scopedCallableInput(locals[calleeLocal].reference);
  if (defer && scopedParameter)
    fail(callee->span, "a scoped callable parameter cannot be invoked through defer", "E230");
  auto target = scopedParameter ? name(callee, true) : expression(callee);
  if (!live()) return neverValue();
  if (target.type->kind == Kind::Box)
    fail(callee->span, "calling a boxed function requires explicit dereference", "E230");
  bool closureCall = target.type->kind == Kind::Closure;
  if ((!closureCall && target.type->kind != Kind::Function) || !types.empty())
    fail(n->span, "expression is not callable");
  if (target.type->cAbi && !unsafeDepth)
    fail(n->span, "external function pointer call requires unsafe", "E240");
  auto contract = calleeLocal >= 0 ? locals[calleeLocal].callableContract : ParameterMode::Value;
  bool unsafeContract = calleeLocal >= 0 && locals[calleeLocal].callableContractUnsafe;
  if (calleeLocal < 0 && owner && callee->kind == NodeKind::Name) {
    auto field = std::ranges::find_if(owner->fields, [&](const Field &f) { return f.decl->name == callee->text; });
    if (field != owner->fields.end())
      if (auto syntax = callableContractSyntax(*owner->def.decl, field->decl->type)) {
        contract = syntax->callableReceiver;
        unsafeContract = syntax->text.starts_with("unsafe");
      }
  }
  if ((target.type->unsafeCallable || unsafeContract) && !unsafeDepth)
    fail(n->span, "calling an unsafe callable requires unsafe", "E240");
  const auto callableReceiver = contract != ParameterMode::Value ? contract : target.type->callableReceiver;
  const bool consumingCall = callee->kind == NodeKind::Move;
  if (contract == ParameterMode::Mut && n->text != "#")
    fail(n->span, "a writable callable constraint requires '#'", "E230");
  if (callableReceiver == ParameterMode::Mut && !consumingCall && n->text != "#")
    requireWritableMarker(n);
  if (n->text == "#" && (consumingCall || callableReceiver != ParameterMode::Mut || !target.writable))
    rejectWritableMarker(n);
  if (closureCall && target.type->callableReceiver == ParameterMode::Move && callee->kind != NodeKind::Move)
    fail(n->span, "this closure must be consumed with move", "E230");
  Value *address = closureCall ? target.type->callEntry : read(target, n->span);
  auto &parts = closureCall ? target.type->callable : target.type->parts;
  if (parts.size() != n->children.size()) fail(n->span, "wrong argument count");
  auto *ret = parts.back();
  p.ensureSized(ret, n->span);
  auto *returnedObject = !target.type->cAbi ? p.inPlaceReturnObject(ret) : nullptr;
  const bool inPlace = returnedObject != nullptr;
  const bool fallibleInPlace = inPlace && ret->kind == Kind::Result;
  if (!inPlace && !p.movable(ret)) fail(n->span, "indirect calls cannot return this immovable type", "E290");
  auto *resultSlot = inPlace ? callResultSlot(n, returnedObject, fallibleInPlace) : nullptr;
  if (defer && ret != p.voidTy)
    fail(n->span, "defer requires a runtime void call; handle errors within the deferred function", "E231");
  std::vector<Value *> values;
  std::vector<llvm::Type *> irTypes;
  std::vector<int> drops, deferredLoans;
  SmallVector<int, 4> borrowedArguments;
  SmallVector<int, 2> transferredBoxes;
  int deferredEnvironment = -1;
  int temporaryEnvironment = -1;
  const auto *captureResult = closureCall && target.type->captureAddressResult
      ? &*target.type->captureAddressResult : nullptr;
  const bool returnsEnvironmentAddress = captureResult &&
      !std::ranges::find(target.type->captures, captureResult->index, &Capture::index)->reference;
  if (returnsEnvironmentAddress && consumingCall)
    fail(callee->span, "the address of a consumed closure environment cannot escape", "E230");
  enter();
  if (closureCall) {
    requireInit(target, n->span);
    const bool writableInvocation = target.type->callableReceiver != ParameterMode::In || n->text == "#";
    // The payload origin describes the referents captured by the closure.
    // Invoking it accesses those borrows but writes writable captures in the
    // environment itself, not through the independent read-only referents.
    checkAccess(target, false, n->span);
    if (defer) validateDeferredBorrow(target, callee->span, defer->scope, true);
    Value *env = target.address;
    if (!env) {
      auto i = bind(" <closure>", target.type, true, read(target, n->span), n->span,
                    returnsEnvironmentAddress ? std::optional(temporaryScope) : std::nullopt);
      recordBorrow(i, target, n->span);
      env = locals[i].slot;
      if (returnsEnvironmentAddress) temporaryEnvironment = i;
      if (defer) deferredEnvironment = i;
    } else {
      if (!target.writable && writableInvocation)
        fail(n->span, "closure with writable captures requires a writable receiver");
      auto environment = target;
      if (target.local >= 0 && !locals[target.local].reference
          && (locals[target.local].slot == env || p.hasReference(locals[target.local].type)))
        environment.origin = {target.local};
      checkAccess(environment, writableInvocation, n->span);
      if (defer) {
        // The closure's own storage must stay live even when the callable
        // also carries shared borrows of an independent source.
        auto loan = borrow(environment, p.reference(target.type, !writableInvocation), callee->span, false);
        validateDeferredBorrow(loan, callee->span, defer->scope);
        deferredLoans.push_back(pinBorrow(loan, callee->span, scopes.size() - 1));
      }
    }
    values.push_back(env);
    irTypes.push_back(env->getType());
  }
  Borrow returnOrigin{};
  bool returnTemporary = false;
  bool temporaryBorrow = target.temporaryBorrow;
  for (std::size_t i = 0; i + 1 < parts.size(); ++i) {
    const auto passing = callableParameterMode(target.type, i);
    if (defer && scopedCallableInput(parts[i]))
      fail(n->children[i + 1]->span, "a scoped callable parameter cannot be saved for a deferred call", "E230");
    auto *parameter = parts[i];
    const bool placed = !target.type->cAbi && !owningParameterMode(passing) && p.inPlaceValueParameter(parameter);
    if (!placed && !p.movable(parameter))
      fail(n->children[i + 1]->span, "this indirect call cannot take an immovable Value argument", "E290");
    auto v = placed ? placedValueArgument(n->children[i + 1], parameter, defer)
                    : argument(n->children[i + 1], parameter, passing);
    if (!live()) {
      leave();
      return neverValue();
    }
    if (!p.scopedViewInput(parts[i])) rejectViewEscape(v, n->children[i + 1]->span);
    if (defer)
      if (auto saved = reserveDeferredArgument(v, n->children[i + 1]->span, defer->scope); saved >= 0)
        deferredLoans.push_back(saved);
    auto *value = placed ? v.address : read(v, n->span);
    if (v.movedBoxFrom >= 0) transferredBoxes.push_back(v.movedBoxFrom);
    temporaryBorrow |= v.temporaryBorrow;
    if (target.type->count == i + 1) {
      returnOrigin = v.origin;
      returnTemporary = v.temporaryBorrow;
    }
    if (p.hasReference(parts[i])) {
      const bool write = !p.copyable(parts[i]);
      checkAccess(v, write, n->span);
      if (write) invalidateOwnedAddresses(v);
      auto loan = borrowSlot(parts[i], scopes.size() - 1);
      locals[loan].origin = v.origin;
      if (v.hasBorrowPayload()) {
        if (defer) deferredLoans.push_back(loan);
        borrowedArguments.push_back(loan);
      }
    }
    if (p.drops(v.type))
      drops.push_back(bind(" <argument " + std::to_string(i) + ">", v.type, true,
                           placed ? nullptr : value, n->span, {}, placed ? value : nullptr));
    values.push_back(value);
    irTypes.push_back(placed ? value->getType() : p.storage(parameter));
  }
  if (closureCall) {
    requireInit(target, callee->span);
    recheckCallBorrow(target.origin, callee->span);
  }
  if (captureResult) {
    if (returnsEnvironmentAddress) {
      if (temporaryEnvironment >= 0 || (target.local >= 0 && !locals[target.local].reference &&
                                       target.address == locals[target.local].slot))
        returnOrigin.root = temporaryEnvironment >= 0 ? temporaryEnvironment : target.local;
      else
        returnOrigin = target.origin;
      if (returnOrigin.canProjectFields && !returnOrigin.alternatives && !returnOrigin.captures)
        returnOrigin.fields.push_back(captureResult->index);
      returnTemporary = temporaryEnvironment >= 0 || target.temporaryBorrow;
    } else if (target.origin.captures) {
      const auto &loans = *target.origin.captures;
      auto matchesCapture = [&](const CapturedLoan &loan) {
        return loan.captureIndex == static_cast<int>(captureResult->index);
      };
      auto loan = std::ranges::find_if(loans, matchesCapture);
      if (loan != loans.end() && std::none_of(std::next(loan), loans.end(), matchesCapture)) {
        returnOrigin = {loan->root, -1, false, {}, loan->fields};
        returnOrigin.subposition = loan->subposition;
        returnOrigin.canProjectFields = loan->canProjectFields;
      }
    }
    if (returnOrigin.root >= 0 && returnOrigin.canProjectFields && !returnOrigin.alternatives &&
        !returnOrigin.captures) {
      returnOrigin.fields.insert(returnOrigin.fields.end(), captureResult->fields.begin(), captureResult->fields.end());
      trackSubposition(returnOrigin);
    }
    returnOrigin.raw = returnOrigin.root >= 0;
  }
  for (auto loan : borrowedArguments) recheckCallBorrow(locals[loan].origin, n->span, transferredBoxes);
  forgetExposedBorrowContents();
  if (!defer)
    for (auto i : drops) setAlive(i, false);
  if (target.type->cAbi) {
    auto params = ArrayRef<Type *>(parts).drop_back();
    p.validateCAbi(ret, params, n->span);
    if (p.hasAggregateCAbi(ret, params)) {
      auto *value = p.callIndirectC(ir, address, ret, params, values, n->span);
      if (defer) {
        for (auto i : deferredLoans) retainDeferredLocal(i, defer->scope);
        registerDefer(cast<CallInst>(value), n->span, *defer);
        for (auto i : drops) setAlive(i, false);
        leave();
        return voidValue();
      }
      leave();
      return ret == p.voidTy ? voidValue() : ValueAt{ret, value};
    }
  }
  if (resultSlot) {
    if (temporaryBorrow)
      fail(n->span, "indirect immovable aggregate call cannot borrow a temporary argument", "E230");
    values.push_back(resultSlot);
  }
  auto *f = ir.CreateCall(p.loweredFunctionType(ret, std::move(irTypes), inPlace), address, values);
  if (target.type->cAbi && p.extendCNarrowInteger()) {
    if (ret->kind == Kind::Int && ret->bits < 32)
      f->addRetAttr(ret->sign ? llvm::Attribute::SExt : llvm::Attribute::ZExt);
    for (unsigned i = 0; i + 1 < parts.size(); ++i)
      if (parts[i]->kind == Kind::Int && parts[i]->bits < 32)
        f->addParamAttr(i, parts[i]->sign ? llvm::Attribute::SExt : llvm::Attribute::ZExt);
  }
  if (defer) {
    if (deferredEnvironment >= 0) retainDeferredLocal(deferredEnvironment, defer->scope);
    for (auto i : deferredLoans) retainDeferredLocal(i, defer->scope);
    registerDefer(f, n->span, *defer);
    for (auto i : drops) setAlive(i, false);
    leave();
    return voidValue();
  }
  leave();
  if (ret == p.neverTy) {
    ir.CreateUnreachable();
    return neverValue();
  }
  if (ret == p.voidTy) return voidValue();
  if (resultSlot)
    return finishPlacedCall(returnedObject, resultSlot, fallibleInPlace ? f : nullptr);
  const bool viewResult = target.type->count && p.checkedViewResult(ret);
  returnOrigin.checkedView = viewResult;
  return trackView({ret, f, nullptr, false, -1, false,
                    (p.hasReference(ret) || viewResult) ? returnTemporary || returnOrigin.root < 0
                                                       : (returnTemporary || temporaryBorrow) && carriesBorrow(ret),
                    returnOrigin}, n->span);
}

} // namespace vqr::detail
