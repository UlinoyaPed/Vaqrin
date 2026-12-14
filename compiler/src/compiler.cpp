#include "compiler_internal.hpp"

#include <array>
#include <llvm/Support/SaveAndRestore.h>

namespace vqr::detail {

std::string path(const Ast &n) {
  if (n->kind == NodeKind::Name || n->kind == NodeKind::TypeName) return n->text;
  if (n->kind == NodeKind::Member) {
    auto base = path(n->children[0]);
    if (!base.empty()) return base + "." + n->text;
  }
  return {};
}

std::string typeKey(std::string key, const std::vector<Type *> &parts) {
  key += '<';
  for (auto *p : parts)
    key += p->name + ",";
  return key + '>';
}

Program::Program(LLVMContext &c, TargetMachine &target, const Options &o, Inputs &sources)
    : context(c), module(std::make_unique<Module>("Vaqrin", c)), options(o), inputs(sources), files(sources.files), root(sources.rootName) {
#if LLVM_VERSION_MAJOR >= 21
  module->setTargetTriple(target.getTargetTriple());
#else
  module->setTargetTriple(target.getTargetTriple().str());
#endif
  module->setDataLayout(target.createDataLayout());
  module->setSourceFileName(root);
  module->addModuleFlag(Module::Warning, "Vaqrin language version", MDString::get(c, "0.1.5"));
  voidTy = add(Kind::Void, llvm::Type::getVoidTy(c), "void");
  neverTy = add(Kind::Never, voidTy->ir, "never");
  boolTy = add(Kind::Bool, llvm::Type::getInt1Ty(c), "bool");
  charTy = add(Kind::Char, llvm::Type::getInt32Ty(c), "char");
  errorTy = add(Kind::Error, llvm::Type::getInt32Ty(c), "ErrorId");
  sizeTy = integer(pointerBits(), false);
  auto *ptr = PointerType::getUnqual(c);
  textTy = add(Kind::Text, StructType::get(c, {ptr, sizeTy->ir, ptr}), "string");
  viewTy = add(Kind::View, StructType::get(c, {ptr, sizeTy->ir}), "str");
  add(Kind::Float, llvm::Type::getFloatTy(c), "f32")->bits = 32;
  add(Kind::Float, llvm::Type::getDoubleTy(c), "f64")->bits = 64;
  if (options.debug) {
    module->addModuleFlag(Module::Warning, "Debug Info Version", DEBUG_METADATA_VERSION);
    const bool codeView = target.getTargetTriple().isWindowsMSVCEnvironment();
    if (codeView)
      module->addModuleFlag(Module::Warning, "CodeView", 1);
    else
      module->addModuleFlag(Module::Warning, "Dwarf Version", 4);
    debug = std::make_unique<DIBuilder>(*module);
    auto *di =
        debug->createFile(std::filesystem::path(files.front().span.source->path).filename().string(), ".");
    // LLDB 20 can find line tables for an unknown DWARF language but cannot
    // load its local types. Use its C type reader for the emitted DWARF records.
    const unsigned language = codeView ? 0xb001 : dwarf::DW_LANG_C;
    unit = debug->createCompileUnit(language, di, "vaqc 0.1.5", options.optimization != 0, "", 0);
  }
  indexFiles();
}

void Program::indexFiles() {
  while (indexed < files.size()) {
    const auto &source = files[indexed++];
    for (const auto &d : source.declarations) {
      auto &group = definitions[key({&source, &d})];
      if (d.name == "main" && !d.external && !d.exported) {
        if (d.kind != DeclKind::Function || !group.empty() || d.visible || d.unsafe || d.comptime)
          fail(d.span, "main must be a unique file-private function with no parameters");
        // Reject invalid entry signatures here, before a general arity error
        // hides the reason or generic declaration checking begins.
        if (hasValuePack(d)) fail(d.params.back().span, "main cannot declare a value pack", "E230");
        if (!d.generics.empty()) fail(d.generics.front().span, "main cannot declare generic parameters", "E230");
        if (!d.params.empty()) fail(d.span, "main must be a unique file-private function with no parameters");
      }
      if (!group.empty() && (d.kind != DeclKind::Function || group.front().decl->kind != DeclKind::Function))
        fail(d.span, "duplicate declaration '" + d.name + "'");
      group.push_back({&source, &d});
      if (auto *hints = options.editorHints; hints && hints->workspace && !source.standard &&
          !d.external && !d.exported && d.name != "main" &&
          (d.kind == DeclKind::Function || d.kind == DeclKind::Global || d.kind == DeclKind::Class ||
           d.kind == DeclKind::Interface || d.kind == DeclKind::Alias || d.kind == DeclKind::Enum ||
           d.kind == DeclKind::Error))
        hints->index(d.nameSpan, d.nameSpan, true);
    }
  }
}

Type *Program::add(Kind kind, llvm::Type *ir, std::string name, std::vector<Type *> parts) {
  Type t{};
  t.kind = kind;
  t.ir = ir;
  t.name = std::move(name);
  t.parts = std::move(parts);
  types.push_back(std::move(t));
  auto *out = &types.back();
  canonical.emplace(out->name, out);
  return out;
}

Type *Program::integer(unsigned bits, bool sign) {
  auto key = std::string(sign ? "i" : "u") + std::to_string(bits);
  if (auto i = canonical.find(key); i != canonical.end()) return i->second;
  auto *t = add(Kind::Int, IntegerType::get(context, bits), key);
  t->bits = bits;
  t->sign = sign;
  return t;
}

Type *Program::pointer(Type *t, bool readOnly) {
  auto key = std::string(readOnly ? "*const " : "*") + t->name;
  if (auto i = canonical.find(key); i != canonical.end()) return i->second;
  auto *address = PointerType::getUnqual(context);
  llvm::Type *representation = address;
  if (t->kind == Kind::Interface) representation = StructType::get(context, {address, address});
  auto *p = add(Kind::Pointer, representation, key, {t});
  p->readOnly = readOnly;
  return p;
}

Type *Program::reference(Type *t, bool readOnly, ParameterMode mode) {
  auto key = std::string(mode == ParameterMode::In ? "in " : mode == ParameterMode::Mut ? "mut "
                         : readOnly ? "ref " : "ref# ") + t->name;
  if (auto i = canonical.find(key); i != canonical.end()) return i->second;
  auto *ref = add(Kind::Reference, pointer(t, readOnly)->ir, key, {t});
  ref->readOnly = readOnly;
  ref->parameterMode = mode;
  ref->scopedCallableLoan = t->kind == Kind::Closure && t->scopedBorrow &&
                           (mode == ParameterMode::Mut || (mode == ParameterMode::In && !copyable(t)));
  return ref;
}

bool Program::hasReference(Type *t) {
  if (t->kind == Kind::Reference || t->scopedBorrow) return true;
  if (t->kind != Kind::Optional && t->kind != Kind::Result && t->kind != Kind::Array &&
      t->kind != Kind::Tuple)
    return false;
  return std::ranges::any_of(t->parts, [&](auto *part) { return hasReference(part); });
}

static bool returnBorrowSource(Type *t) {
  return t->kind == Kind::Reference && !scopedCallableInput(t) &&
         (t->parameterMode == ParameterMode::In || t->parameterMode == ParameterMode::Mut);
}

static bool mutableReferenceResult(Type *t) {
  if (t->kind == Kind::Reference) return !t->readOnly;
  if (t->kind != Kind::Optional && t->kind != Kind::Result && t->kind != Kind::Array &&
      t->kind != Kind::Tuple)
    return false;
  return std::ranges::any_of(t->parts, mutableReferenceResult);
}

bool Program::readonlyView(Type *t) const {
  if (!t) return false;
  if (t == viewTy) return true;
  if (t->kind != Kind::Slice || !t->readOnly) return false;
  auto kind = t->parts[0]->kind;
  return kind == Kind::Int || kind == Kind::Bool || kind == Kind::Char || kind == Kind::Float;
}

bool Program::wrappedReadonlyView(Type *t) const {
  return t && (t->kind == Kind::Optional || t->kind == Kind::Result) && readonlyView(t->parts[0]);
}

bool Program::checkedViewResult(Type *t) const {
  return readonlyView(t) || wrappedReadonlyView(t);
}

bool Program::scopedViewInput(Type *t) const {
  return t->kind == Kind::Reference && t->parameterMode == ParameterMode::In && readonlyView(t->parts[0]);
}

bool Program::canNarrowAddressPermission(Type *from, Type *target) {
  return from && target && from->kind == target->kind &&
         (target->kind == Kind::Pointer || target->kind == Kind::Slice) &&
         !from->readOnly && target->readOnly && from->parts == target->parts;
}

bool Program::interfacePointerShape(Type *from, Type *target) {
  return from && target && from->kind == Kind::Pointer && target->kind == Kind::Pointer &&
         from->parts[0]->kind == Kind::Class && target->parts[0]->kind == Kind::Interface &&
         (target->readOnly || !from->readOnly);
}

bool Program::canAdaptInterfacePointer(Type *from, Type *target, Span use) {
  if (!interfacePointerShape(from, target)) return false;
  auto *object = from->parts[0];
  ensureSized(object, use);
  return object->conformances.contains(target->parts[0]);
}

bool Program::canAdaptViewInput(Type *from, Type *target) const {
  if (!from) return false;
  if (from->kind == Kind::Reference) from = from->parts[0];
  return (target == viewTy && from == textTy) ||
         (target->kind == Kind::Slice && target->readOnly && from->kind == Kind::Slice &&
          !from->readOnly && from->parts == target->parts);
}

bool Program::viewContractSource(Type *parameter) const {
  if (!returnBorrowSource(parameter)) return false;
  auto *source = parameter->parts[0];
  return source == textTy || source->kind == Kind::Array || source->kind == Kind::Class;
}

int Program::borrowParameter(Definition def, const std::vector<Type *> &params, Type *result, bool receiver) {
  const auto &source = def.decl->borrowSource;
  const bool view = !source.empty() && checkedViewResult(result);
  if (view && (def.decl->external || def.decl->comptime))
    fail(def.decl->span, "checked view source requires a runtime Vaqrin function", "E230");
  if (!hasReference(result) && !view) {
    if (!source.empty()) fail(def.decl->span, "borrow source requires a reference or checked readonly view result for a 'from' clause", "E230");
    return -1;
  }
  if (receiver && source == "self") {
    if (def.decl->consumingReceiver)
      fail(def.decl->span, "cannot return a borrow from a consumed receiver", "E230");
    if (def.decl->readOnly && mutableReferenceResult(result))
      fail(def.decl->span, "mutable reference result requires a mutable source", "E230");
    return 0;
  }
  int found = -1;
  for (unsigned i = 0; i < def.decl->params.size(); ++i) {
    auto *param = params[i + receiver];
    if (view ? !viewContractSource(param) : !returnBorrowSource(param)) continue;
    if (!source.empty() && def.decl->params[i].name != source) continue;
    if (found >= 0)
      fail(def.decl->span, "reference result requires an explicit borrow source", "E230");
    found = i + receiver;
  }
  if (found < 0)
    fail(def.decl->span, "reference result requires a valid borrow source ('in', 'mut', or 'from self')", "E230");
  if (params[found]->readOnly && mutableReferenceResult(result))
    fail(def.decl->span, "mutable reference result requires a mutable source", "E230");
  return found;
}

std::size_t Program::functionBorrow(ArrayRef<Type *> parameters, Type *result, std::size_t explicitSource,
                                    Span span) {
  if (!hasReference(result)) {
    if (!explicitSource) return 0;
    if (!checkedViewResult(result) || explicitSource > parameters.size() ||
        !viewContractSource(parameters[explicitSource - 1]))
      fail(span, "checked readonly view requires a named 'in' or 'mut' source with owning storage", "E230");
    return explicitSource;
  }
  if (explicitSource != 0) {
    if (explicitSource > parameters.size() || !returnBorrowSource(parameters[explicitSource - 1]))
      fail(span, "borrow source must identify an 'in' or 'mut' parameter", "E230");
    if (parameters[explicitSource - 1]->readOnly && mutableReferenceResult(result))
      fail(span, "mutable reference result requires a mutable source", "E230");
    return explicitSource;
  }
  std::size_t source = 0;
  for (std::size_t i = 0; i < parameters.size(); ++i) {
    if (!returnBorrowSource(parameters[i])) continue;
    if (source) fail(span, "reference result requires 'from name' to identify its source", "E230");
    source = i + 1;
  }
  if (!source) fail(span, "reference result requires an 'in' or 'mut' parameter", "E230");
  if (parameters[source - 1]->readOnly && mutableReferenceResult(result))
    fail(span, "mutable reference result requires a mutable source", "E230");
  return source;
}

Type *Program::box(Type *t) {
  if (hasReference(t)) fail({}, "references cannot be stored in Box allocations", "E230");
  auto key = '^' + t->name;
  if (auto i = canonical.find(key); i != canonical.end()) return i->second;
  auto *address = PointerType::getUnqual(context);
  if (!allocationContext)
    allocationContext = add(Kind::AllocationContext, StructType::get(context, {address, address, address}),
                            "<allocation context>");
  return add(Kind::Box, StructType::get(context, {address, allocationContext->ir}), key, {t});
}

std::pair<Type *, Constant *> Program::boxLayout(Type *element, Type *allocator) {
  auto allocation = methods(allocator, "alloc", false).front();
  auto *type = this->type(allocation.decl->params.front().type, *allocation.file);
  ensureSized(type, allocation.decl->span);
  const auto &layout = module->getDataLayout();
  auto size = std::max<std::uint64_t>(1, layout.getTypeAllocSize(storage(element)).getFixedValue());
  auto alignment = layout.getABITypeAlign(storage(element)).value();
  return {type, ConstantStruct::get(cast<StructType>(type->ir),
                                   {ConstantInt::get(sizeTy->ir, size), ConstantInt::get(sizeTy->ir, alignment)})};
}

Function *Program::boxRelease(Type *element, Type *allocator) {
  auto key = std::pair{element, allocator};
  if (auto cached = allocatorReleaseFunctions.find(key); cached != allocatorReleaseFunctions.end())
    return cached->second;
  auto *address = PointerType::getUnqual(context);
  auto *fn = Function::Create(FunctionType::get(voidTy->ir, {address, address, address}, false),
                              GlobalValue::InternalLinkage, "vqr.box.release", *module);
  fn->setDoesNotThrow();
  allocatorReleaseFunctions.emplace(key, fn);
  auto [layoutType, layout] = boxLayout(element, allocator);
  auto method = methods(allocator, "free", false).front();
  auto index = static_cast<unsigned>(method.decl - allocator->def.decl->members.data());
  IRBuilder<> builder(BasicBlock::Create(context, "entry", fn));
  auto *function = builder.CreateLoad(address, builder.CreateConstGEP1_32(address, fn->getArg(1), index));
  auto *signature = FunctionType::get(voidTy->ir, {address, address, layoutType->ir}, false);
  builder.CreateCall(signature, function, {fn->getArg(0), fn->getArg(2), layout})->setDoesNotThrow();
  builder.CreateRetVoid();
  return fn;
}

Type *Program::slice(Type *t, bool readOnly) {
  auto key = std::string(readOnly ? "[]const " : "[]") + t->name;
  if (auto i = canonical.find(key); i != canonical.end()) return i->second;
  auto *s =
      add(Kind::Slice, StructType::get(context, {PointerType::getUnqual(context), sizeTy->ir}), key, {t});
  s->readOnly = readOnly;
  return s;
}

Type *Program::rawStorage(Type *element, Span span) {
  if (hasReference(element)) fail(span, "raw storage cannot contain safe references", "E230");
  ensureSized(element, span);
  if (element == neverTy) fail(span, "never has no storage");
  auto key = "<raw storage " + element->name + ">";
  if (auto item = canonical.find(key); item != canonical.end()) return item->second;
  std::array layout{storage(element)};
  return add(Kind::RawStorage, StructType::get(context, layout), key, {element});
}

Type *Program::aggregate(Kind kind, std::vector<Type *> parts, std::uint64_t count, bool cAbi,
                         std::vector<unsigned> moveParameters, bool unsafeCallable,
                         std::vector<unsigned> ownedParameters) {
  std::string key;
  switch (kind) {
  case Kind::Array:
    key = '[' + std::to_string(count) + ']' + parts[0]->name;
    break;
  case Kind::Optional:
    key = '?' + parts[0]->name;
    break;
  case Kind::Result:
    key = '!' + parts[0]->name;
    break;
  case Kind::Function:
    key = typeKey(cAbi ? "extern C func" : "func", parts);
    if (unsafeCallable) key.insert(0, "unsafe ");
    if (count != 0) key += " borrow(" + std::to_string(count) + ')';
    for (auto index : moveParameters) key += " move(" + std::to_string(index) + ')';
    for (auto index : ownedParameters) key += " owned(" + std::to_string(index) + ')';
    break;
  default:
    key = typeKey("tuple", parts);
    break;
  }
  if (auto i = canonical.find(key); i != canonical.end()) return i->second;
  llvm::Type *ir;
  if (kind == Kind::Array)
    ir = ArrayType::get(storage(parts[0]), count);
  else if (kind == Kind::Optional)
    ir = StructType::get(context, {boolTy->ir, storage(parts[0])});
  else if (kind == Kind::Result)
    ir = StructType::get(context, {errorTy->ir, storage(parts[0])});
  else if (kind == Kind::Function)
    ir = PointerType::getUnqual(context);
  else {
    std::vector<llvm::Type *> fields;
    for (auto *p : parts)
      fields.push_back(storage(p));
    ir = StructType::get(context, fields);
  }
  auto *out = add(kind, ir, key, std::move(parts));
  out->count = count;
  out->cAbi = cAbi;
  out->unsafeCallable = unsafeCallable;
  out->moveParameters = std::move(moveParameters);
  out->ownedParameters = std::move(ownedParameters);
  return out;
}

std::string Program::import(const File &file, std::string_view name) {
  return inputs.qualifier(file, name);
}

std::vector<Definition> Program::resolve(const File &f, std::string_view name, Span span) {
  auto dot = name.find('.');
  auto symbol = dot == name.npos ? name : name.substr(dot + 1);
  if (symbol == "main" && dot != name.npos) return {};
  auto package = dot == name.npos ? inputs.scope(f, name, span) : inputs.qualifier(f, name.substr(0, dot));
  indexFiles();
  if (package.empty()) return {};
  auto id = package + (symbol == "main" ? ":" + f.identity : "") + "." + std::string(symbol);
  auto i = definitions.find(id);
  if (i == definitions.end()) return {};
  auto out = i->second;
  if (package != f.module) {
    std::erase_if(out, [&](auto d) { return !d.decl->visible; });
    if (out.empty()) fail(span, "declaration '" + std::string(name) + "' is private");
  }
  return out;
}

bool Program::scalarCAbi() const {
  auto triple = targetTriple();
  return triple.isX86() || triple.isARM() || triple.isThumb() || triple.isAArch64();
}

bool Program::extendCNarrowInteger() const {
  auto triple = targetTriple();
  return (triple.isX86() && !triple.isOSWindows()) || triple.isARM() || triple.isThumb() ||
         (triple.isAArch64() && triple.isOSDarwin());
}

std::pair<Type *, Constant *> Program::genericValue(const Ast &arg, const File &file, Type *expected,
                                                    const Types &types, const Constants &values) {
  if (expected->kind != Kind::Int && expected->kind != Kind::Bool && expected->kind != Kind::Float &&
      expected->kind != Kind::Char)
    fail(arg->span, "comptime generic parameters require scalar types", "E290");
  auto expression = arg;
  if (arg->kind == NodeKind::TypeName && arg->children.empty()) {
    expression = std::make_shared<Node>(*arg);
    expression->kind = NodeKind::Name;
  }
  return evaluate(expression, file, expected, types, values);
}

bool Program::isCoreTuple(const File &file, std::string_view name) const {
  const auto dot = name.find('.');
  if (dot == name.npos)
    return name == "Tuple" && file.standard && file.package == "core";
  if (name.substr(dot + 1) != "Tuple") return false;
  const auto module = inputs.qualifier(file, name.substr(0, dot));
  return !module.empty() && std::ranges::any_of(files, [&](const File &candidate) {
    return candidate.standard && candidate.package == "core" && candidate.module == module;
  });
}

Type *Program::named(std::string name, const File &file, Span span, const Types &generics,
                     const std::vector<Ast> &args, const Constants &values, Span occurrence) {
  if (auto i = generics.find(name); i != generics.end() && args.empty()) return i->second;
  if (isCoreTuple(file, name)) {
    if (args.empty()) fail(span, "core.Tuple requires at least one type argument", "E201");
    auto tuple = std::make_shared<Node>();
    tuple->kind = NodeKind::TypeTuple;
    tuple->span = span;
    tuple->children = args;
    return type(tuple, file, generics, values);
  }
  auto defs = resolve(file, name, span);
  if (!defs.empty()) {
    auto d = defs.front();
    const auto kind = d.decl->kind;
    if (d.decl->generator)
      fail(span, "a generator name denotes a factory; infer its concrete type from a call", "E201");
    if (kind != DeclKind::Alias && kind != DeclKind::Class && kind != DeclKind::Enum &&
        kind != DeclKind::Interface)
      fail(span, "'" + name + "' does not name a type");
    if (auto *hints = options.editorHints; hints && hints->workspace && !file.standard && !d.file->standard)
      hints->index(occurrence, d.decl->nameSpan, false);
    if (args.size() != d.decl->generics.size()) fail(span, "wrong number of type arguments for " + name);
    Types substitutions;
    Constants constants;
    std::vector<Type *> typeArgs;
    for (std::size_t i = 0; i < args.size(); ++i) {
      const auto &parameter = d.decl->generics[i];
      if (parameter.comptime) {
        auto *expected = type(parameter.type, *d.file, substitutions, constants);
        constants.emplace(parameter.name, genericValue(args[i], file, expected, generics, values));
      } else {
        auto *arg = type(args[i], file, generics, values);
          substitutions.emplace(parameter.name, arg);
        typeArgs.push_back(arg);
      }
    }
    if (kind == DeclKind::Alias || kind == DeclKind::Interface)
      for (const auto &parameter : d.decl->generics)
        if (!parameter.comptime && parameter.type &&
            !satisfies(substitutions.at(parameter.name), parameter.type, *d.file, substitutions, constants))
          fail(span, "type arguments do not satisfy declared constraints");
    if (kind != DeclKind::Alias) return nominal(d, typeArgs, false, constants);
    if (!aliases.insert(d.decl).second) fail(span, "cyclic type alias '" + name + "'");
    auto *t = type(d.decl->type, *d.file, substitutions, constants);
    aliases.erase(d.decl);
    return t;
  }
  if (name == "__vqr_RawStorage") {
    if (!file.standard) fail(span, "raw storage type is private to the Vaqrin standard library");
    if (args.size() != 1) fail(span, "raw storage requires one element type");
    return rawStorage(type(args[0], file, generics, values), span);
  }
  if (name == "Box" && args.size() == 1) return box(type(args[0], file, generics, values));
  if (!args.empty()) fail(span, "unsupported generic type '" + name + "'", "E290");
  if (name == "usize") return sizeTy;
  if (name == "isize") return integer(pointerBits(), true);
  if (name == "c_int") return integer(32, true);
  if (name == "c_char") {
    auto triple = targetTriple();
    if (!scalarCAbi()) fail(span, "this target has no C scalar type profile", "E290");
    bool arm = triple.isARM() || triple.isThumb() || triple.isAArch64();
    return integer(8, !arm || triple.isOSDarwin() || triple.isOSWindows());
  }
  if (auto i = canonical.find(name); i != canonical.end()) return i->second;
  if (name.size() > 1 && (name[0] == 'i' || name[0] == 'u') && name[1] >= '0' && name[1] <= '9') {
    unsigned width = 0;
    auto result = std::from_chars(name.data() + 1, name.data() + name.size(), width);
    if (result.ec == std::errc{} && result.ptr == name.data() + name.size() && width >= 1 && width <= 128)
      return integer(width, name[0] == 'i');
    fail(span, "supported integer widths are 1 through 128");
  }
  fail(span, "unknown type '" + name + "'");
}

Type *Program::type(const Ast &n, const File &file, const Types &generics, const Constants &values) {
  CompileTimings::Scope timer(options.compileTimings, CompileTimings::Types);
  if (n->kind == NodeKind::TypeName || n->kind == NodeKind::Name)
    return named(n->text, file, n->span, generics, n->children, values,
                 n->bindingSpans.empty() ? n->span : n->bindingSpans.front());
  if (n->kind == NodeKind::TypeArray) {
    if (!n->children[0]) fail(n->span, "inferred array length only applies to constructors");
    auto [integer, c] = evaluate(n->children[0], file, nullptr, generics, values);
    if (integer->kind != Kind::Int) fail(n->span, "array length must be an integer");
    auto len = cast<ConstantInt>(c)->getValue();
    if ((integer->sign && len.isNegative()) || len.getActiveBits() > pointerBits() - 1)
      fail(n->span, "array length exceeds the target object size");
    auto *element = type(n->children[1], file, generics, values);
    ensureSized(element, n->span);
    if (hasReference(element) && (!copyable(element) || drops(element)))
      fail(n->span, "arrays of references require copyable, non-owning elements", "E230");
    auto size = module->getDataLayout().getTypeAllocSize(storage(element)).getFixedValue();
    auto limit = (std::uint64_t{1} << (pointerBits() - 1)) - 1;
    if (size && len.getZExtValue() > limit / size)
      fail(n->span, "array layout exceeds the target object size");
    return aggregate(Kind::Array, {element}, len.getZExtValue());
  }
  if (n->kind == NodeKind::TypeTuple || n->kind == NodeKind::TypeFunction) {
    std::vector<Type *> parts;
    std::vector<unsigned> moveParameters, ownedParameters;
    for (const auto &a : n->children) {
      auto mode = parameterMode(a);
      if (mode == ParameterMode::Move) moveParameters.push_back(parts.size());
      if (mode == ParameterMode::Owned) ownedParameters.push_back(parts.size());
      auto *part = type(a, file, generics, values);
      if (scopedCallableInput(part) && mode != part->parameterMode)
        fail(a->span, "a scoped callable loan requires a matching explicit parameter mode", "E230");
      parts.push_back(part);
      if (n->kind == NodeKind::TypeFunction && mode == ParameterMode::Value)
        pendingValueParameters.emplace_back(part, a->span);
    }
    if (n->type) {
      parts.push_back(type(n->type, file, generics, values));
      const bool c = n->text.ends_with("C");
      if (c && (!moveParameters.empty() || !ownedParameters.empty() || !n->names.empty() || std::ranges::any_of(parts, [&](auto *part) {
            return hasReference(part) || (part->kind == Kind::Pointer && !part->ir->isPointerTy());
          })))
        fail(n->span, "references and interface views cannot use the C ABI");
      std::size_t source = 0;
      if (!n->names.empty()) {
        const auto &text = n->names.front();
        auto end = text.data() + text.size();
        auto parsed = std::from_chars(text.data(), end, source);
        if (parsed.ec != std::errc{} || parsed.ptr != end || source == 0)
          fail(n->bindingSpans.front(), "borrow source must be a 1-based parameter index", "E230");
      }
      source = functionBorrow(ArrayRef<Type *>(parts).drop_back(), parts.back(), source, n->span);
      return aggregate(Kind::Function, parts, source, c, std::move(moveParameters),
                       n->text.starts_with("unsafe"), std::move(ownedParameters));
    }
    for (auto *t : parts)
      ensureSized(t, n->span);
    return aggregate(Kind::Tuple, parts);
  }
  if (n->kind == NodeKind::TypePrefix) {
    auto *inner = type(n->children[0], file, generics, values);
    auto mode = parameterMode(n);
    if (owningParameterMode(mode)) {
      ensureSized(inner, n->span);
      if (!validMoveParameter(inner))
        fail(n->span, n->text + " parameter requires an owning, movable type", "E230");
      return inner;
    }
    // Borrow the physical environment for immediate invocation or forwarding.
    if ((mode == ParameterMode::In || mode == ParameterMode::Mut) &&
        inner->kind == Kind::Closure && inner->scopedBorrow)
      return reference(inner, mode == ParameterMode::In, mode);
    // A call-scoped read-only borrow of a copyable reference aggregate
    // preserves its existing provenance; pointers and exclusive borrows do not.
    if (n->text != "?" && n->text != "!" && hasReference(inner) &&
        !(mode == ParameterMode::In && inner->kind != Kind::Reference && copyable(inner) && !drops(inner)))
      fail(n->span, "indirect storage of a reference-bearing type is not supported", "E230");
    if (n->text == "*" || n->text == "*const") return pointer(inner, n->text == "*const");
    if (mode == ParameterMode::In || mode == ParameterMode::Mut) {
      if (inner == voidTy || inner == neverTy) fail(n->span, "reference requires an object type");
      return reference(inner, mode != ParameterMode::Mut, mode);
    }
    if (n->text == "^") return box(inner);
    if (n->text == "[]" || n->text == "[]const") return slice(inner, n->text == "[]const");
    if (n->text == "?" || n->text == "!") {
      ensureSized(inner, n->span);
      return aggregate(n->text == "?" ? Kind::Optional : Kind::Result, {inner});
    }
    fail(n->span, "unsupported type constructor '" + n->text + "'", "E290");
  }
  fail(n->span, "expected a type argument");
}

std::string Program::attribute(const Decl &d, std::string_view key) {
  for (const auto &a : d.attributes)
    if (a.name == key) return a.value;
  return {};
}

Type *Program::nominal(Definition d, const std::vector<Type *> &args, bool complete,
                        const Constants &values) {
  CompileTimings::Scope timer(options.compileTimings, CompileTimings::Types);
  if (std::ranges::any_of(args, [&](auto *argument) { return hasReference(argument); }))
    fail(d.decl->span, "nominal types cannot store reference type arguments", "E230");
  if (args.size() + values.size() != d.decl->generics.size())
    fail(d.decl->span, "wrong number of type arguments for " + d.decl->name);
  auto id = args.empty() ? key(d) : typeKey(key(d), args);
  for (const auto &[name, value] : values) {
    std::string operand;
    raw_string_ostream output(operand);
    value.second->printAsOperand(output, false);
    id += "." + name + "=" + value.first->name + ":" + operand;
  }
  Type *t;
  if (auto i = canonical.find(id); i != canonical.end())
    t = i->second;
  else {
    auto kind = d.decl->kind == DeclKind::Enum ? Kind::Enum :
                d.decl->kind == DeclKind::Interface ? Kind::Interface : Kind::Class;
    auto *layout = kind == Kind::Interface ? voidTy->ir : StructType::create(context, id);
    t = add(kind, layout, id, args);
    t->def = d;
    t->scopedBorrow = (kind == Kind::Class || kind == Kind::Enum) &&
                      attribute(*d.decl, "borrowed") == "scoped";
    t->comptimeArguments = values;
  }
  if (complete) ensureSized(t, d.decl->span);
  return t;
}

void Program::ensureSized(Type *t, Span span) {
  if (t->kind == Kind::Generator) {
    lower(*t->generatorFactory);
    return;
  }
  if (t->kind == Kind::Interface) fail(span, "an interface has no by-value representation");
  if ((t->kind != Kind::Class && t->kind != Kind::Enum) || t->filled) return;
  if (t->filling) fail(span, "recursive by-value layout of '" + t->name + "'");
  t->filling = true;
  ++layoutDepth;
  fill(t, classTypes(t));
  t->filling = false;
  t->filled = true;
  if (!t->def.decl->generics.empty()) layoutConstraints.push_back(t);
  if (t->kind == Kind::Class) {
    validateConsumingOverloads(t);
    validatePromotions(t);
    validateInterfaces(t);
  }
  --layoutDepth;
  if (layoutDepth || checkingLayoutConstraints) return;
  checkingLayoutConstraints = true;
  while (!layoutConstraints.empty()) {
    auto *instance = layoutConstraints.back();
    layoutConstraints.pop_back();
    const auto substitutions = classTypes(instance);
    const auto &definition = instance->def;
    for (const auto &g : definition.decl->generics)
      if (!g.comptime && g.type &&
          !satisfies(substitutions.at(g.name), g.type, *definition.file, substitutions,
                     instance->comptimeArguments))
        fail(g.span, "type argument '" + substitutions.at(g.name)->name +
                         "' does not satisfy " + g.type->text);
  }
  checkingLayoutConstraints = false;
}

static bool containsLayoutMember(const std::vector<Decl> &members) {
  return std::ranges::any_of(members, [](const Decl &member) {
    if (member.kind != DeclKind::Conditional) return member.kind != DeclKind::Function;
    return containsLayoutMember(member.members) || containsLayoutMember(member.otherwise);
  });
}

void Program::fill(Type *t, const Types &substitutions) {
  const auto &d = *t->def.decl;
  std::set<std::string> names;
  std::vector<llvm::Type *> layout;
  auto collect = [&](auto &&self, const std::vector<Decl> &members) -> void {
    for (const auto &member : members) {
      if (member.kind == DeclKind::Conditional) {
        // Conditional methods do not affect the class's storage. Resolve them
        // only when needed, after pointer-backed recursive layout can finish.
        if (!t->scopedBorrow && !containsLayoutMember(member.members) &&
            !containsLayoutMember(member.otherwise)) {
          t->members.push_back(&member);
          continue;
        }
        auto [_, condition] = evaluate(member.body, *t->def.file, boolTy, substitutions,
                                        t->comptimeArguments);
        self(self, cast<ConstantInt>(condition)->isOne() ? member.members : member.otherwise);
      } else {
        t->members.push_back(&member);
      }
    }
  };
  collect(collect, d.members);
  bool referenceField = false;
  auto validateBorrowField = [&](Type *field, Span span) {
    if (field->kind == Kind::Reference && field->readOnly)
      referenceField = true;
    else if (field->kind != Kind::Int && field->kind != Kind::Bool &&
             field->kind != Kind::Char && field->kind != Kind::Float)
      fail(span, "scoped borrow fields require a read-only reference or scalar", "E230");
  };
  if (t->kind == Kind::Class) {
    t->cAbi = attribute(d, "repr") == "C";
    if (t->scopedBorrow && std::ranges::any_of(d.attributes, [](const auto &a) { return a.name != "borrowed"; }))
      fail(d.span, "a scoped borrow record cannot declare other class attributes", "E230");
    for (const auto *member : t->members) {
      const auto &m = *member;
      if (t->scopedBorrow && m.kind == DeclKind::Function) {
        if (!m.associated && (!m.readOnly || m.name == "init" || m.name == "deinit" ||
            m.name == "copy" || m.name == "clone"))
          fail(m.span, "a scoped borrow record can only declare const methods and static factories", "E230");
      } else if (t->scopedBorrow && (m.kind != DeclKind::Field || m.embed)) {
        fail(m.span, "a scoped borrow record can only declare fields, const methods and static factories", "E230");
      }
      if (m.kind != DeclKind::Field) continue;
      if (!names.insert(m.name).second) fail(m.span, "duplicate field '" + m.name + "'");
      auto *field = m.type ? type(m.type, *t->def.file, substitutions, t->comptimeArguments)
                           : evaluate(m.body, *t->def.file, nullptr, substitutions, t->comptimeArguments).first;
      ensureSized(field, m.span);
      if (t->scopedBorrow) {
        if (hasReference(field) && m.body)
          fail(m.span, "scoped reference fields require an explicit initializer", "E230");
        validateBorrowField(field, m.span);
      } else if (hasReference(field)) {
        fail(m.span, "reference fields require #borrowed: scoped", "E230");
      }
      if (auto *hints = options.editorHints; hints && hints->workspace && !t->def.file->standard)
        hints->index(m.nameSpan, m.nameSpan, true);
      t->fields.push_back({&m, field, static_cast<unsigned>(layout.size())});
      layout.push_back(storage(field));
    }
    auto copy = attribute(d, "copy");
    if (copy == "enable" && !methods(t, "deinit", false).empty() && methods(t, "copy", false).empty())
      fail(d.span, "copy-enabled class with deinit requires a copy method");
  } else {
    auto repr = attribute(d, "repr");
    auto *tag = repr.empty() ? integer(32, false) : named(repr, *t->def.file, d.span);
    if (tag->kind != Kind::Int) fail(d.span, "enum representation must be an integer");
    t->bits = tag->bits;
    t->sign = tag->sign;
    layout.push_back(tag->ir);
    APInt next(tag->bits + 2, 0);
    for (const auto &m : d.members) {
      if (!names.insert(m.name).second) fail(m.span, "duplicate enum member '" + m.name + "'");
      if (m.body) {
        auto [k, c] = evaluate(m.body, *t->def.file, nullptr, substitutions, t->comptimeArguments);
        if (k->kind != Kind::Int) fail(m.span, "enum tag must be an integer");
        auto v = cast<ConstantInt>(c)->getValue();
        next = k->sign ? v.sext(v.getBitWidth() + 1) : v.zext(v.getBitWidth() + 1);
      }
      if (!fits(next, tag->bits, tag->sign)) fail(m.span, "enum tag out of range");
      auto value = next.sextOrTrunc(tag->bits);
      if (std::ranges::any_of(t->variants, [&](const auto &v) { return v.tag == value; }))
        fail(m.span, "duplicate enum tag");
      Variant v{m.name, value, {}, static_cast<unsigned>(layout.size())};
      for (const auto &a : m.params) {
        auto *field = type(a.type, *t->def.file, substitutions, t->comptimeArguments);
        ensureSized(field, a.span);
        if (t->scopedBorrow) validateBorrowField(field, a.span);
        else if (hasReference(field)) fail(a.span, "reference fields require #borrowed: scoped", "E230");
        v.fields.push_back(field);
        layout.push_back(storage(field));
      }
      t->variants.push_back(std::move(v));
      next = next.sext(std::max(tag->bits + 2, next.getBitWidth())) + 1;
    }
  }
  if (t->scopedBorrow && !referenceField)
    fail(d.span, "a scoped borrow type requires a read-only reference field", "E230");
  cast<StructType>(t->ir)->setBody(layout);
}

std::vector<const Decl *> Program::resolvedMembers(Type *t, std::string_view name,
                                                    std::optional<bool> associated) {
  auto matches = [&](const Decl &member) {
    return name.empty() || (member.kind == DeclKind::Function && member.name == name &&
                            (!associated || member.associated == *associated));
  };
  auto mayMatch = [&](auto &&self, const Decl &member) -> bool {
    if (member.kind != DeclKind::Conditional) return matches(member);
    auto search = [&](const Decl &branch) { return self(self, branch); };
    return std::ranges::any_of(member.members, search) || std::ranges::any_of(member.otherwise, search);
  };
  std::vector<const Decl *> out;
  auto collect = [&](auto &&self, const Decl &member) -> void {
    if (member.kind != DeclKind::Conditional) {
      if (matches(member)) out.push_back(&member);
      return;
    }
    if (!mayMatch(mayMatch, member)) return;
    // Compile-time evaluation may itself look up members. Reject an actual
    // dependency cycle rather than recursing in the compiler.
    using Active = std::pair<Type *, const Decl *>;
    static thread_local std::vector<Active> active;
    Active key{t, &member};
    if (std::ranges::find(active, key) != active.end())
      fail(member.span, "cycle in compile-time method selection", "E220");
    active.push_back(key);
    struct PopActive {
      std::vector<Active> &entries;
      ~PopActive() { entries.pop_back(); }
    } guard{active};
    auto [_, condition] =
        evaluate(member.body, *t->def.file, boolTy, classTypes(t), t->comptimeArguments);
    for (const auto &child : cast<ConstantInt>(condition)->isOne() ? member.members : member.otherwise)
      self(self, child);
  };
  for (const auto *member : t->members) collect(collect, *member);
  return out;
}

std::vector<Definition> Program::methods(Type *t, std::string_view name, bool isStatic, bool keepHidden) {
  std::vector<Definition> out;
  if (t->kind == Kind::Interface && !isStatic) {
    for (const auto &method : t->def.decl->members)
      if (method.name == name) out.push_back({t->def.file, &method});
    return out;
  }
  if (t->kind == Kind::Generator) {
    if (!isStatic)
      for (const auto &method : t->generatorMethods)
        if (method.name == name) out.push_back({t->def.file, &method});
    return out;
  }
  if (t->kind != Kind::Class) return out;
  if (!t->filling) ensureSized(t, t->def.decl->span);
  for (const auto *member : resolvedMembers(t, name, isStatic))
    if (member->kind == DeclKind::Function && member->name == name && member->associated == isStatic)
      out.push_back({t->def.file, member});
  if (isStatic || name == "init" || name == "deinit" || name == "copy" || name == "clone")
    return out;
  for (const auto &field : t->fields) {
    if (!field.decl->embed) continue;
    for (auto method : methods(field.type, name, false)) {
      if (!method.decl->visible || !method.publicPath) continue;
      if (!method.declaringType) method.declaringType = field.type;
      if (!keepHidden && method.decl->generics.empty() && !hasComptimeParameters(*method.decl) && !hasValuePack(*method.decl)) {
        auto hidden = std::ranges::any_of(out, [&](const auto &local) {
          if (!local.receiverPath.empty() || local.decl->readOnly != method.decl->readOnly ||
              local.decl->consumingReceiver != method.decl->consumingReceiver ||
              !local.decl->generics.empty() || hasComptimeParameters(*local.decl) || hasValuePack(*local.decl) ||
              local.decl->params.size() != method.decl->params.size())
            return false;
          auto *actual = method.declaringType;
          return parameters(local, classTypes(t), nullptr, t->comptimeArguments) ==
                 parameters(method, classTypes(actual), nullptr, actual->comptimeArguments);
        });
        if (hidden) continue;
      }
      method.receiverPath.insert(method.receiverPath.begin(), field.index);
      method.publicPath = field.decl->visible;
      out.push_back(std::move(method));
    }
  }
  return out;
}

void Program::validateConsumingOverloads(Type *type) {
  auto hasConsumingMethod = [&](auto &&visit, const Decl &decl) -> bool {
    auto childConsumes = [&](const Decl &child) { return visit(visit, child); };
    return decl.consumingReceiver || std::ranges::any_of(decl.members, childConsumes) ||
           std::ranges::any_of(decl.otherwise, childConsumes);
  };
  if (std::ranges::none_of(type->members, [&](const auto *decl) {
        return hasConsumingMethod(hasConsumingMethod, *decl);
      })) return;
  const auto members = resolvedMembers(type);
  const auto substitutions = classTypes(type);
  auto signature = [&](const Decl &member) {
    auto types = parameters({type->def.file, &member}, substitutions, nullptr, type->comptimeArguments);
    for (auto *&parameter : types)
      if (parameter->parameterMode != ParameterMode::Value) parameter = parameter->parts.front();
    return types;
  };
  for (const auto *member : members) {
    if (!member->consumingReceiver || !member->generics.empty() || hasComptimeParameters(*member) || hasValuePack(*member)) continue;
    for (const auto *other : members) {
      if (other->kind != DeclKind::Function || other->consumingReceiver || other->associated ||
          other->name != member->name || other->params.size() != member->params.size() ||
          !other->generics.empty() || hasComptimeParameters(*other) || hasValuePack(*other))
        continue;
      if (signature(*member) == signature(*other))
        fail(member->span, "an overload cannot differ only by consuming receiver permission", "E230");
    }
  }
}

void Program::validatePromotions(Type *type) {
  if (std::ranges::none_of(type->fields, [](const auto &field) { return field.decl->embed; })) return;
  auto substitutions = classTypes(type);
  for (const auto *own : resolvedMembers(type)) {
    if (own->kind != DeclKind::Function || own->associated || !own->generics.empty() ||
        hasComptimeParameters(*own) || hasValuePack(*own))
      continue;
    auto params = parameters({type->def.file, own}, substitutions, nullptr, type->comptimeArguments);
    for (const auto &method : methods(type, own->name, false, true)) {
      const auto &member = *method.decl;
      if (!method.declaringType || member.readOnly != own->readOnly ||
          member.consumingReceiver != own->consumingReceiver || !member.generics.empty() ||
          hasComptimeParameters(member) || hasValuePack(member) || member.params.size() != own->params.size())
        continue;
      auto *nested = method.declaringType;
      auto nestedTypes = classTypes(nested);
      if (params != parameters(method, nestedTypes, nullptr, nested->comptimeArguments)) continue;
      auto *local = this->type(own->type, *type->def.file, substitutions, type->comptimeArguments);
      auto *inherited = this->type(member.type, *method.file, nestedTypes, nested->comptimeArguments);
      if (local != inherited) fail(own->span, "method result conflicts with an embedded method");
    }
  }
}

void Program::validateInterfaces(Type *type) {
  const auto &declaration = *type->def.decl;
  auto substitutions = classTypes(type);
  for (const auto &attribute : declaration.attributes) {
    if (attribute.name != "implements") continue;
    for (const auto &syntax : attribute.types) {
      auto *interface = this->type(syntax, *type->def.file, substitutions, type->comptimeArguments);
      if (interface->kind != Kind::Interface) fail(syntax->span, "#implements requires an interface");
      auto [entry, inserted] = type->conformances.try_emplace(interface);
      if (!inserted) fail(syntax->span, "duplicate interface in #implements");
      auto expectedTypes = classTypes(interface);
      expectedTypes["Self"] = type;
      for (const auto &requirement : interface->def.decl->members) {
        bool generic = !requirement.generics.empty() || hasComptimeParameters(requirement);
        Definition wanted{interface->def.file, &requirement};
        std::vector<Type *> expected;
        Type *result = nullptr;
        if (!generic) {
          expected = parameters(wanted, expectedTypes, nullptr, interface->comptimeArguments);
          result = this->type(requirement.type, *wanted.file, expectedTypes, interface->comptimeArguments);
        }
        std::vector<Definition> matches;
        for (auto found : methods(type, requirement.name, false)) {
          const auto &method = *found.decl;
          if (hasValuePack(method) || !method.visible || !found.publicPath || method.unsafe != requirement.unsafe ||
              method.readOnly != requirement.readOnly || method.consumingReceiver != requirement.consumingReceiver ||
              method.params.size() != requirement.params.size() ||
              method.comptime != requirement.comptime)
            continue;
          if (!std::ranges::equal(method.params, requirement.params, {},
                                 [](const auto &param) { return parameterMode(param.type); },
                                 [](const auto &param) { return parameterMode(param.type); }))
            continue;
          auto *owner = found.declaringType ? found.declaringType : type;
          auto methodTypes = classTypes(owner);
          if (generic) {
            if (matchesGenericInterface(wanted, expectedTypes, interface->comptimeArguments,
                                        found, methodTypes, owner->comptimeArguments))
              matches.push_back(std::move(found));
            continue;
          }
          if (!method.generics.empty() || hasComptimeParameters(method)) continue;
          auto actual = parameters(found, methodTypes, nullptr, owner->comptimeArguments);
          if (actual != expected) continue;
          if (this->type(method.type, *found.file, methodTypes, owner->comptimeArguments) != result) continue;
          if (hasReference(result) || checkedViewResult(result)) {
            actual.insert(actual.begin(), pointer(owner, method.readOnly));
            auto expectedReceiver = expected;
            expectedReceiver.insert(expectedReceiver.begin(), pointer(interface, requirement.readOnly));
            if (borrowParameter(found, actual, result, true) !=
                borrowParameter(wanted, expectedReceiver, result, true))
              continue;
          }
          matches.push_back(std::move(found));
        }
        auto own = std::ranges::find_if(matches, [](const auto &method) { return method.receiverPath.empty(); });
        if (own != matches.end() && matches.size() > 1)
          std::erase_if(matches, [](const auto &method) { return !method.receiverPath.empty(); });
        if (matches.size() != 1)
          fail(syntax->span, "'" + type->name + "' must have one public implementation of " +
                                 interface->name + "." + requirement.name);
        entry->second.push_back(std::move(matches.front()));
      }
    }
  }
  // The mutable protocol includes the exact read operation. Publish its
  // validated implementation for ordinary generic bounds and interface calls.
  std::vector<std::pair<Type *, Definition>> reads;
  for (const auto &[contract, methods] : type->conformances) {
    if (indexAccess(contract->def) != IndexAccess::Write) continue;
    auto definitions = resolve(*contract->def.file, "Indexable", declaration.span);
    if (definitions.size() != 1 || indexAccess(definitions.front()) != IndexAccess::Read)
      fail(declaration.span, "MutableIndexable requires the standard Indexable declaration");
    auto *read = nominal(definitions.front(), contract->parts, false);
    auto method = std::ranges::find_if(methods, [](const Definition &m) { return m.decl->readOnly; });
    if (method == methods.end()) fail(declaration.span, "MutableIndexable requires a read implementation");
    reads.emplace_back(read, *method);
  }
  for (const auto &[contract, method] : reads)
    type->conformances.try_emplace(contract, std::vector<Definition>{method});
}

GlobalVariable *Program::interfaceTable(Type *type, Type *interface, Span span) {
  ensureSized(type, span);
  auto conformance = type->conformances.find(interface);
  if (conformance == type->conformances.end())
    fail(span, "'" + type->name + "' does not implement '" + interface->name + "'");
  auto id = std::pair{type, interface};
  if (auto cached = interfaceTables.find(id); cached != interfaceTables.end()) return cached->second;
  const auto &methods = conformance->second;
  auto *layout = ArrayType::get(PointerType::getUnqual(context), methods.size());
  auto *table = new GlobalVariable(*module, layout, true, GlobalValue::PrivateLinkage,
                                   Constant::getNullValue(layout), "vqr.interface");
  interfaceTables.emplace(id, table);
  std::vector<Constant *> functions;
  for (const auto &method : methods) {
    if (!method.decl->generics.empty() || hasComptimeParameters(*method.decl)) {
      functions.push_back(ConstantPointerNull::get(PointerType::getUnqual(context)));
      continue;
    }
    auto *owner = method.declaringType ? method.declaringType : type;
    auto &entry = function(method, classTypes(owner), owner);
    functions.push_back(interfaceThunk(type, method, entry));
    lower(entry);
  }
  table->setInitializer(ConstantArray::get(layout, functions));
  return table;
}

Function *Program::interfaceThunk(Type *type, const Definition &method, FunctionEntry &entry) {
  if (!entry.valueParametersInPlace && std::ranges::any_of(entry.parameters,
        [&](Type *t) { return inPlaceValueParameter(t); }))
    fail(method.decl->nameSpan, "the interface implementation lacks a final-slot Value parameter ABI", "E290");
  if (entry.returnsInPlace != (inPlaceReturnObject(entry.result) != nullptr))
    fail(method.decl->nameSpan, "the interface implementation lacks a final-slot return ABI", "E290");
  if (method.receiverPath.empty()) return entry.ir;
  auto *thunk = Function::Create(entry.ir->getFunctionType(), GlobalValue::InternalLinkage,
                                 "vqr.interface.receiver", *module);
  thunk->setDoesNotThrow();
  IRBuilder<> builder(BasicBlock::Create(context, "entry", thunk));
  Type *current = type;
  Value *address = thunk->getArg(0);
  for (auto field : method.receiverPath) {
    address = builder.CreateStructGEP(current->ir, address, field);
    current = current->fields[field].type;
  }
  std::vector<Value *> parameters{address};
  for (unsigned i = 1; i < thunk->arg_size(); ++i) parameters.push_back(thunk->getArg(i));
  auto *call = builder.CreateCall(entry.ir, parameters);
  if (entry.result == neverTy) builder.CreateUnreachable();
  else if (call->getType()->isVoidTy()) builder.CreateRetVoid();
  else builder.CreateRet(call);
  return thunk;
}

bool Program::satisfies(Type *t, const Ast &constraint, const File &file, const Types &generics,
                        const Constants &values) {
  ensureSized(t, constraint->span);
  for (auto item = constraint; item; item = item->tail) {
    if (item->kind == NodeKind::TypeFunction) {
      auto *signature = type(item, file, generics, values);
      const bool closure = t->kind == Kind::Closure;
      if ((!closure && t->kind != Kind::Function) || t->cAbi != signature->cAbi ||
          (t->unsafeCallable && !signature->unsafeCallable) ||
          (closure ? t->callable : t->parts) != signature->parts ||
          t->moveParameters != signature->moveParameters || t->ownedParameters != signature->ownedParameters ||
          t->count != signature->count)
        return false;
      if (item->callableReceiver == ParameterMode::Move) {
        if (!validMoveParameter(t)) return false;
      } else if (t->callableReceiver == ParameterMode::Move ||
                 (t->callableReceiver == ParameterMode::Mut && item->callableReceiver == ParameterMode::In)) {
        return false;
      }
      continue;
    }
    const auto &name = item->text;
    if (numericCapability(name)) {
      if (!item->children.empty()) fail(item->span, "numeric capability takes no type arguments", "E230");
      const bool integer = t->kind == Kind::Int, floating = t->kind == Kind::Float;
      const bool satisfied = name == "Numeric" ? integer || floating
          : name == "Float" ? floating
          : name == "Integer" ? integer
          : name == "SignedInteger" ? integer && t->sign : integer && !t->sign;
      if (!satisfied) return false;
    } else if (name == "Display") {
      if (!item->children.empty() || !displayable(t)) return false;
    } else if (name == "Copyable" || name == "Movable" || name == "Sendable" || name == "Shareable") {
      if (!item->children.empty()) fail(item->span, "built-in capability takes no type arguments", "E230");
      auto result = name == "Copyable" ? copyable(t) : name == "Movable" ? movable(t)
                                                                  : transferable(t, name == "Shareable");
      if (!result) return false;
    } else {
      auto *interface = type(item, file, generics, values);
      if (interface->kind != Kind::Interface)
        fail(item->span, "a generic constraint must be an interface or a built-in trait");
      if (!t->conformances.contains(interface)) return false;
    }
  }
  return true;
}

// Initial concrete Display domain. The general user-defined Writer
// protocol is a subsequent ADR-019/020 migration, not a Copyable alias.
bool Program::displayable(Type *t) const {
  return t == textTy || t == viewTy || t == boolTy || t->kind == Kind::Float ||
         (t->kind == Kind::Int && t->bits <= 64);
}

void Program::verifyValueParameter(Type *t, ParameterMode mode, Span span) {
  if (mode == ParameterMode::Owned) {
    ensureSized(t, span);
    if (!validMoveParameter(t)) fail(span, "owned parameter requires an owning, movable type", "E230");
    return;
  }
  if (mode != ParameterMode::Value) return;
  if (t->kind != Kind::Interface) ensureSized(t, span);
  if (!copyable(t))
    fail(span, "Value parameter requires a Copyable type, but '" + t->name +
                   "' is not Copyable; use in, mut, or move as appropriate", "E230");
}

bool Program::copyable(Type *t) {
  if (t->kind == Kind::Reference) return t->readOnly;
  if (t->kind == Kind::Interface || t->kind == Kind::Generator) return false;
  if (t->kind == Kind::Box || t->kind == Kind::Allocation || t->kind == Kind::RawStorage) return false;
  if (t->kind == Kind::Closure)
    return std::ranges::all_of(t->captures, [&](const auto &c) {
      return c.reference ? !c.writable : copyable(c.type);
    });
  if (t->kind == Kind::Class) {
    auto mode = attribute(*t->def.decl, "copy");
    if (mode == "disabled") return false;
    if (mode == "enable" && !methods(t, "copy", false).empty()) return true;
    if (!methods(t, "deinit", false).empty()) return false;
    return std::ranges::all_of(t->fields, [&](const auto &f) { return copyable(f.type); });
  }
  if (t->kind == Kind::Enum)
    return std::ranges::all_of(t->variants, [&](const auto &v) {
      return std::ranges::all_of(v.fields, [&](auto *f) { return copyable(f); });
    });
  if (t->kind == Kind::Optional || t->kind == Kind::Result || t->kind == Kind::Array ||
      t->kind == Kind::Tuple)
    return std::ranges::all_of(t->parts, [&](auto *f) { return copyable(f); });
  return true;
}

bool Program::movable(Type *t) {
  if (t->kind == Kind::Interface) return false;
  if (t->kind == Kind::RawStorage) return movable(t->parts[0]);
  if (t->kind == Kind::Class)
    return attribute(*t->def.decl, "move") != "disabled" &&
           std::ranges::all_of(t->fields, [&](const auto &f) { return movable(f.type); });
  if (t->kind == Kind::Enum)
    return std::ranges::all_of(t->variants, [&](const auto &v) {
      return std::ranges::all_of(v.fields, [&](auto *f) { return movable(f); });
    });
  if (t->kind == Kind::Optional || t->kind == Kind::Result || t->kind == Kind::Array ||
      t->kind == Kind::Tuple)
    return std::ranges::all_of(t->parts, [&](auto *f) { return movable(f); });
  return true;
}

bool Program::validMoveParameter(Type *t) {
  return movable(t) && (!hasReference(t) || t->kind == Kind::Closure);
}

bool Program::transferable(Type *t, bool shared) {
  std::set<std::pair<Type *, bool>> inspecting;
  auto trait = [&](auto &&self, Type *type, bool shared) -> bool {
    if (!inspecting.emplace(type, shared).second) return true;
    auto check = [&](Type *inner) { return self(self, inner, shared); };
    ensureSized(type, {});
    bool allowed = false;
    switch (type->kind) {
    case Kind::Void:
    case Kind::Bool:
    case Kind::Char:
    case Kind::Int:
    case Kind::Float:
    case Kind::Text:
    case Kind::Error:
    case Kind::Function:
      allowed = true;
      break;
    case Kind::Array:
    case Kind::Tuple:
    case Kind::Optional:
    case Kind::Result:
      allowed = std::ranges::all_of(type->parts, check);
      break;
    case Kind::Class: {
      const auto &file = *type->def.file;
      auto name = type->def.decl->name;
      if (file.standard && file.package == "cell" && name == "OnceLock")
        allowed = check(type->parts[0]);
      else if (file.standard && file.package == "thread" && name == "Thread")
        allowed = !shared && check(type->parts[0]);
      else if (file.standard && file.package == "channel" && name == "Receiver")
        allowed = !shared && check(type->parts[0]);
      else if (file.standard && file.package == "task" && name == "Task")
        allowed = !shared && check(type->parts[0]);
      else if (file.standard && file.package == "sync" && name == "Mutex")
        allowed = self(self, type->parts[0], false);
      else if (file.standard && file.package == "mem" && (name == "Shared" || name == "Weak"))
        allowed = self(self, type->parts[0], true);
      else if (shared && file.standard && file.package == "cell")
        allowed = false;
      else if (file.standard && file.package == "coll" && name == "Vec")
        allowed = false;
      else if (file.standard && file.package == "coll" && name == "FixedVec")
        allowed = check(type->parts[0]);
      // The private queue uses the default allocator.
      else if (file.standard && file.package == "channel" && name == "Queue")
        allowed = check(type->parts[0]);
      // The logging queue owns a deep, default-allocator copy of each record.
      else if (file.standard && file.package == "log" && name == "QueuedRecord")
        allowed = !shared;
      // These private gRPC adapters transfer only default-allocator buffers
      // and share handlers under the stable-address registration contract.
      else if (file.standard && file.package == "grpc" &&
               (name == "ConcurrentInput" || name == "ConcurrentOutput" ||
                name == "ConcurrentStreamInput" || name == "StreamCommand" || name == "StreamReply"))
        allowed = !shared;
      // Select registrations borrow stable storage protected by the mailbox mutex.
      else if (file.standard && file.package == "channel" && name == "Mailbox")
        allowed = !shared && check(type->parts[0]);
      else
        allowed = std::ranges::all_of(type->fields, [&](const auto &field) { return check(field.type); });
      break;
    }
    case Kind::Enum:
      allowed = std::ranges::all_of(type->variants, [&](const auto &variant) {
        return std::ranges::all_of(variant.fields, check);
      });
      break;
    case Kind::Closure:
      allowed = std::ranges::all_of(type->captures, [&](const auto &capture) {
        return !capture.reference && (!shared || !capture.writable) && check(capture.type);
      });
      break;
    default:
      break;
    }
    inspecting.erase({type, shared});
    return allowed;
  };
  return trait(trait, t, shared);
}

bool Program::drops(Type *t) {
  if (t->kind == Kind::Text) return heapAvailable();
  if (t->kind == Kind::Generator) return true;
  if (t->kind == Kind::Box || t->kind == Kind::Allocation || t->kind == Kind::PatternRemainder) return true;
  if (t->kind == Kind::Closure)
    return std::ranges::any_of(t->captures, [&](const auto &c) { return !c.reference && drops(c.type); });
  if (t->kind == Kind::Class)
    return !methods(t, "deinit", false).empty() ||
           std::ranges::any_of(t->fields, [&](const auto &f) { return drops(f.type); });
  if (t->kind == Kind::Enum)
    return std::ranges::any_of(t->variants, [&](const auto &v) {
      return std::ranges::any_of(v.fields, [&](auto *f) { return drops(f); });
    });
  if (t->kind == Kind::Optional || t->kind == Kind::Result || t->kind == Kind::Array ||
      t->kind == Kind::Tuple)
    return std::ranges::any_of(t->parts, [&](auto *f) { return drops(f); });
  return false;
}

bool Program::customCopy(Type *t) {
  if (t->kind == Kind::Text) return heapAvailable();
  if (t->kind == Kind::Closure)
    return std::ranges::any_of(t->captures,
                               [&](const auto &c) { return !c.reference && customCopy(c.type); });
  if (t->kind == Kind::Class)
    return (attribute(*t->def.decl, "copy") == "enable" && !methods(t, "copy", false).empty()) ||
           std::ranges::any_of(t->fields, [&](const auto &f) { return customCopy(f.type); });
  if (t->kind == Kind::Enum)
    return std::ranges::any_of(t->variants, [&](const auto &v) {
      return std::ranges::any_of(v.fields, [&](auto *f) { return customCopy(f); });
    });
  if (t->kind == Kind::Optional || t->kind == Kind::Result || t->kind == Kind::Array ||
      t->kind == Kind::Tuple)
    return std::ranges::any_of(t->parts, [&](auto *f) { return customCopy(f); });
  return false;
}

Function *Program::dropGlue(Type *t) {
  if (auto i = dropFunctions.find(t); i != dropFunctions.end()) return i->second;
  auto *signature = FunctionType::get(voidTy->ir, {PointerType::getUnqual(context)}, false);
  auto *f = Function::Create(signature, GlobalValue::InternalLinkage, "vqr.drop." + t->name, *module);
  f->setDoesNotThrow();
  dropFunctions.emplace(t, f);
  if (t->kind != Kind::PatternRemainder) buildDropGlue(t, f);
  return f;
}

void Program::buildDropGlue(Type *t, Function *function) {
  Body body(*this, files.front(), function, voidTy);
  body.emitDrop(t, function->getArg(0));
  body.ir.CreateRetVoid();
}

Function *Program::copyGlue(Type *t, Span span) {
  if (auto i = copyFunctions.find(t); i != copyFunctions.end()) return i->second;
  auto *pointer = PointerType::getUnqual(context);
  auto *signature = FunctionType::get(voidTy->ir, {pointer, pointer}, false);
  auto *f = Function::Create(signature, GlobalValue::InternalLinkage, "vqr.copy." + t->name, *module);
  f->setDoesNotThrow();
  copyFunctions.emplace(t, f);
  Body body(*this, files.front(), f, voidTy);
  body.emitCopy(t, f->getArg(0), f->getArg(1), span);
  body.ir.CreateRetVoid();
  return f;
}

Constant *Program::bytes(const std::string &text) {
  if (auto i = strings.find(text); i != strings.end()) return i->second;
  auto *data = ConstantDataArray::getString(context, text, true);
  auto *global =
      new GlobalVariable(*module, data->getType(), true, GlobalValue::PrivateLinkage, data, "text");
  global->setUnnamedAddr(GlobalValue::UnnamedAddr::Global);
  return strings.emplace(text, global).first->second;
}

Value *Program::standardStream(IRBuilder<> &builder, bool error) {
  auto *ptr = PointerType::getUnqual(context);
  auto target = targetTriple();
  if (target.isWindowsMSVCEnvironment()) {
    auto iob =
        module->getOrInsertFunction("__acrt_iob_func", FunctionType::get(ptr, {builder.getInt32Ty()}, false));
    return builder.CreateCall(iob, {builder.getInt32(error ? 2 : 1)});
  }
  auto symbol = target.isOSDarwin() ? (error ? "__stderrp" : "__stdoutp") : (error ? "stderr" : "stdout");
  auto *stream = module->getGlobalVariable(symbol);
  if (!stream)
    stream = new GlobalVariable(*module, ptr, false, GlobalValue::ExternalLinkage, nullptr, symbol);
  return builder.CreateLoad(ptr, stream);
}

std::uint32_t Program::errorCode(Definition def, std::string_view member) {
  if (def.file->standard && def.file->package == "mem" && def.decl->name == "AllocationError" &&
      member == "OutOfMemory")
    return 0xfffffffc;
  if (def.file->standard && def.file->package == "io" && def.decl->name == "IoError" &&
      member == "WriteFailed")
    return 0xfffffffd;
  if (def.file->standard && def.file->package == "convert" && def.decl->name == "NumericError" &&
      member == "OutOfRange")
    return 0xfffffffe;
  if (!std::ranges::any_of(def.decl->members, [&](const auto &m) { return m.name == member; }))
    fail(def.decl->span, "unknown error member '" + std::string(member) + "'");
  std::uint32_t n = 1;
  for (const auto &[_, ds] : definitions)
    for (auto d : ds) {
      if (d.decl->kind != DeclKind::Error) continue;
      for (const auto &m : d.decl->members) {
        if (d.decl == def.decl && m.name == member) return n;
        ++n;
      }
    }
  return 0;
}

std::pair<Type *, Constant *> Program::globalInitializer(Definition def, Type *expected) {
  const auto &node = def.decl->body;
  const auto evaluateSource = [&] { return evaluate(node, *def.file, expected, {}); };
  // Inferred-length arrays of explicitly typed integer literals depend only
  // on the source text and compiler version. Leave general CTFE on the normal path.
  if (!def.file->standard || !def.decl->readOnly || expected || options.editorHints ||
      node->kind != NodeKind::Array || node->children.size() < 1024 || node->type->children[0])
    return evaluateSource();
  const auto &elementSyntax = node->type->children[1];
  if (elementSyntax->kind != NodeKind::TypeName ||
      (elementSyntax->text != "u32" && elementSyntax->text != "u64") ||
      !std::ranges::all_of(node->children, [&](const Ast &child) {
        return child->kind == NodeKind::Number && child->text.ends_with(elementSyntax->text);
      }))
    return evaluateSource();

  const auto &cache = inputs.standardCache();
  const auto path = cache.tableEntry(*node->span.source, def.decl->nameSpan.begin);
  if (path.empty()) return evaluateSource();
  auto *element = type(elementSyntax, *def.file);
  const auto count = node->children.size();
  const auto size = count * (element->bits / 8);
  if (auto bytes = cache.loadTable(path, size)) {
    auto *array = aggregate(Kind::Array, {element}, count);
    return {array, ConstantDataArray::getRaw(*bytes, count, element->ir)};
  }
  auto result = evaluateSource();
  if (auto *data = dyn_cast<ConstantDataArray>(result.second)) {
    auto bytes = data->getRawDataValues();
    if (bytes.size() == size) cache.storeTable(path, bytes);
  }
  return result;
}

GlobalEntry &Program::global(Definition d) {
  auto id = key(d);
  auto &g = globals[id];
  if (g.resolving) fail(d.decl->span, "cyclic initializer for '" + id + "'", "E220");
  if (g.ir) return g;
  g.resolving = true;
  g.def = d;
  if (!d.decl->body) fail(d.decl->span, "package binding requires a compile-time initializer");
  auto *expected = d.decl->type ? type(d.decl->type, *d.file) : nullptr;
  auto [t, c] = globalInitializer(d, expected);
  if (hasReference(t)) fail(d.decl->span, "references cannot be stored at package scope", "E230");
  ensureSized(t, d.decl->span);
  if (t->kind == Kind::Text) {
    auto *storage = c->getAggregateElement(2u);
    if (!d.decl->readOnly || !storage || !storage->isNullValue())
      fail(d.decl->span, "package string bindings require static immutable storage");
  } else if (drops(t) || t->kind == Kind::Void) {
    fail(d.decl->span, "type cannot be stored in a package binding");
  }
  g.type = t;
  g.ir = new GlobalVariable(*module, storage(t), d.decl->readOnly,
                            d.decl->visible && options.emit != "exe" ? GlobalValue::ExternalLinkage : GlobalValue::InternalLinkage, c,
                            "vqr." + id);
  g.resolving = false;
  return g;
}

Definition Program::specializePacks(Definition definition, std::size_t argumentCount,
                                    std::size_t standaloneTypeCount) {
  const bool values = hasValuePack(*definition.decl);
  const bool heterogeneous = hasTypePack(*definition.decl);
  if (!values && !heterogeneous) return definition;
  if (!acceptsArity(*definition.decl, argumentCount))
    fail(definition.decl->span, "too few arguments for value pack", "E202");
  const auto first = definition.decl->params.size() - (values ? 1 : 0);
  const auto count = values ? argumentCount - first : standaloneTypeCount;
  auto [it, inserted] = packInstances.try_emplace(std::pair{definition.decl, count}, *definition.decl);
  auto &specialized = it->second;
  if (inserted) {
    Parameter pack{};
    if (values) {
      pack = specialized.params.back();
      specialized.params.pop_back();
      specialized.expandedPackName = pack.name;
      specialized.expandedPackType = pack.type;
      pack.pack = false;
    }
    if (heterogeneous) {
      // Each element gets a distinct type variable, so the ordinary call
      // solver checks its constraint, conversions and ownership independently.
      auto parameter = specialized.generics.back();
      specialized.generics.pop_back();
      parameter.pack = false;
      std::vector<Ast> types;
      for (std::size_t i = 0; i < count; ++i) {
        parameter.name = " <pack type " + std::to_string(i) + ">";
        specialized.generics.push_back(parameter);
        auto type = std::make_shared<Node>();
        type->kind = NodeKind::TypeName;
        type->span = parameter.span;
        type->text = parameter.name;
        types.push_back(type);
        if (!values) continue;
        auto item = pack;
        if (parameterMode(pack.type) == ParameterMode::Value) item.type = type;
        else {
          item.type = std::make_shared<Node>(*pack.type);
          item.type->children = {type};
        }
        item.name = " <pack " + pack.name + " " + std::to_string(i) + ">";
        specialized.expandedPackElements.push_back(item.name);
        specialized.params.push_back(std::move(item));
      }
      // Empty heterogeneous packs have no element constraint to check.
      // The lexical audit already validated the forwarding mode.
      if (!count) specialized.expandedPackType.reset();
      auto expand = [&](auto &&self, const Ast &node) -> Ast {
        if (!node) return {};
        auto copy = std::make_shared<Node>(*node);
        copy->children.clear();
        for (const auto &child : node->children) {
          if (child && child->kind == NodeKind::PackExpansion && child->text == "type") {
            copy->children.insert(copy->children.end(), types.begin(), types.end());
          } else copy->children.push_back(self(self, child));
        }
        copy->type = self(self, node->type);
        copy->tail = self(self, node->tail);
        for (auto &param : copy->parameters) param.type = self(self, param.type);
        if (copy->kind == NodeKind::Generic && copy->children.size() == 1) return copy->children.front();
        return copy;
      };
      specialized.type = expand(expand, specialized.type);
      specialized.body = expand(expand, specialized.body);
      for (std::size_t i = 0; i < first; ++i)
        specialized.params[i].type = expand(expand, specialized.params[i].type);
    }
    while (specialized.params.size() < argumentCount) {
      pack.name = " <pack " + specialized.expandedPackName + " " +
                  std::to_string(specialized.expandedPackElements.size()) + ">";
      specialized.expandedPackElements.push_back(pack.name);
      specialized.params.push_back(pack);
    }
  }
  definition.decl = &specialized;
  return definition;
}

bool hasComptimeParameters(const Decl &d) {
  return std::ranges::any_of(d.params, [](const auto &p) { return p.comptime; });
}

std::vector<Type *> Program::parameters(Definition d, const Types &types, Type *owner,
                                        const Constants &values, std::optional<unsigned> *invalidMove) {
  if (hasValuePack(*d.decl)) fail(d.decl->span, "value pack requires a direct statically specialized call", "E290");
  // An empty specialization still has a declared element type and mode.
  if (const auto &syntax = d.decl->expandedPackType;
      syntax && d.decl->expandedPackElements.empty()) {
    const auto mode = parameterMode(syntax);
    auto *element = type(syntax, *d.file, types, values);
    ensureSized(element, syntax->span);
    if (scopedCallableInput(element) && mode != element->parameterMode)
      fail(syntax->span, "a scoped callable loan requires a matching explicit parameter mode", "E230");
    verifyValueParameter(element, mode, syntax->span);
  }
  std::vector<Type *> params;
  if (owner && !d.decl->associated) params.push_back(pointer(owner, d.decl->readOnly));
  for (unsigned i = 0; i < d.decl->params.size(); ++i) {
    const auto &param = d.decl->params[i];
    auto mode = parameterMode(param.type);
    if ((param.comptime || d.decl->external || d.decl->exported) && mode != ParameterMode::Value)
      fail(param.span, "parameter modes require a native runtime parameter", "E230");
    const bool checkMoveForCandidate = invalidMove && owningParameterMode(mode);
    auto *t = type(checkMoveForCandidate ? param.type->children.front() : param.type, *d.file, types, values);
    ensureSized(t, param.span);
    if (checkMoveForCandidate && !validMoveParameter(t)) {
      *invalidMove = i;
      return {};
    }
    if (scopedCallableInput(t) && mode != t->parameterMode)
      fail(param.span, "a scoped callable loan requires a matching explicit parameter mode", "E230");
    params.push_back(t);
  }
  return params;
}

Type *Program::inPlaceReturnObject(Type *result) {
  auto *object = result->kind == Kind::Result ? result->parts[0] : result;
  const bool aggregate = object->kind == Kind::Class || object->kind == Kind::Tuple || object->kind == Kind::Array;
  return aggregate && !movable(object) && !hasReference(result) ? object : nullptr;
}

bool Program::inPlaceValueParameter(Type *t) {
  return t->parameterMode == ParameterMode::Value && !movable(t) &&
         copyable(t) && !hasReference(t);
}

FunctionType *Program::loweredFunctionType(Type *result, std::vector<llvm::Type *> parameters, bool inPlace) {
  if (!inPlace) return FunctionType::get(result->ir, parameters, false);
  parameters.push_back(PointerType::getUnqual(context));
  return FunctionType::get(result->kind == Kind::Result ? errorTy->ir : voidTy->ir, parameters, false);
}

FunctionEntry &Program::function(Definition d, Types substitutions, Type *owner, Constants values) {
  CompileTimings::Scope timer(options.compileTimings, CompileTimings::Instantiation);
  auto &decl = *d.decl;
  if (owner) values.insert(owner->comptimeArguments.begin(), owner->comptimeArguments.end());
  auto params = parameters(d, substitutions, owner, values);
  const unsigned receiverOffset = owner && !decl.associated;
  if (decl.consumingReceiver && owner->kind == Kind::Class && !movable(owner))
    fail(decl.span, "a consuming method requires a Movable receiver", "E230");
  for (unsigned i = 0; i < decl.params.size(); ++i)
    verifyValueParameter(params[receiverOffset + i], parameterMode(decl.params[i].type), decl.params[i].span);
  std::string id = owner ? owner->name + "." + decl.name : key(d);
  std::vector<Type *> genericTypes;
  for (const auto &g : decl.generics)
    if (!g.comptime) genericTypes.push_back(substitutions.at(g.name));
  auto overloadParams = params;
  for (auto *&param : overloadParams) {
    if (param->parameterMode != ParameterMode::Value)
      param = param->parts[0];
  }
  auto instance = typeKey(typeKey(id, genericTypes), overloadParams);
  if (!decl.expandedPackName.empty()) instance += ".pack." + std::to_string(decl.params.size() - decl.expandedPackElements.size());
  for (const auto &[name, value] : values) {
    std::string operand;
    raw_string_ostream output(operand);
    value.second->printAsOperand(output, false);
    instance += '.' + name + '=' + operand;
  }
  if (auto f = functions.find(instance); f != functions.end()) {
    if (f->second.def.decl != d.decl) fail(decl.span, "duplicate overload '" + id + "'");
    return f->second;
  }
  Type *item = nullptr, *ret = nullptr;
  if (decl.generator) {
    item = type(decl.type, *d.file, substitutions, values);
    ensureSized(item, decl.span);
    if (!movable(item) || item == neverTy || generatorBorrowed(item, decl.span, false))
      fail(decl.type->span, "generator Item must be movable and cannot contain checked or unproven borrows", "E230");
    for (unsigned i = 0; i < params.size(); ++i)
      if (generatorBorrowed(params[i], decl.params[i].span))
        fail(decl.params[i].span, "generator parameter cannot retain checked or unproven borrows", "E230");
    ret = add(Kind::Generator, StructType::create(context, "vqr.frame." + instance),
              "generator " + instance);
    ret->def = d;
    for (unsigned i = 0; i < ret->generatorMethods.size(); ++i) {
      auto &method = ret->generatorMethods[i];
      method.kind = DeclKind::Function;
      method.span = method.nameSpan = decl.nameSpan;
      method.name = i == 0 ? "next" : "close";
      method.visible = true;
    }
  } else if (owner && owner->kind == Kind::Generator) {
    ret = decl.name == "next" ? aggregate(Kind::Optional, {owner->generatorFactory->generatorItem}) : voidTy;
  } else {
    ret = type(decl.type, *d.file, substitutions, values);
    ensureSized(ret, decl.span);
  }
  borrowParameter(d, params, ret, owner && !decl.associated);
  const bool nativeValueCopy = !decl.external && !decl.exported && !decl.generator &&
                               !decl.comptime;
  // Special members have additional lowering paths, including copy glue
  // that calls the implementation outside the ordinary invocation pipeline.
  const bool ordinaryNativeCall = !owner ? decl.name != "main"
      : owner->kind == Kind::Class && (decl.associated ||
        (decl.name != "copy" && decl.name != "clone" && decl.name != "init" &&
         decl.name != "deinit" && !decl.name.starts_with("operator")));
  // Constructors use the ordinary argument pipeline for stack, heap and
  // delegating calls, even though their receiver is a construction destination.
  const bool nativeConstructor = owner && owner->kind == Kind::Class && !decl.associated && decl.name == "init";
  const bool valueParametersInPlace = nativeValueCopy && (ordinaryNativeCall || nativeConstructor);
  const bool copyResult = owner && !decl.associated && decl.name == "copy";
  const bool returnsInPlace = nativeValueCopy && (ordinaryNativeCall || copyResult) && inPlaceReturnObject(ret);
  if ((!movable(ret) && !returnsInPlace) || std::ranges::any_of(params, [&](auto *t) {
        return !movable(t) && !(valueParametersInPlace && inPlaceValueParameter(t)) &&
               !(nativeValueCopy && copyable(t) && !customCopy(t));
      }))
    fail(decl.span, "immovable returns and non-structural immovable Value parameters need final-slot lowering",
         "E290");
  if (decl.external || decl.exported) {
    if (!scalarCAbi()) fail(decl.span, "this target has no C ABI profile", "E290");
    if (hasComptimeParameters(decl) || !decl.generics.empty())
      fail(decl.span, "C functions require a fixed runtime signature");
    if (!cSymbols.insert(decl.name).second) fail(decl.span, "duplicate C symbol '" + decl.name + "'");
    if (d.file->standard && decl.external && decl.name.starts_with("__vqr_io_") && !hostedLinux64()) {
      if (decl.name.starts_with("__vqr_io_reactor_"))
        fail(decl.span, "the epoll reactor requires hosted GNU/Linux x86-64 or AArch64", "E290");
      if (!hostedMac64())
        fail(decl.span, "host I/O requires hosted GNU/Linux or macOS on x86-64 or AArch64", "E290");
    }
    if (d.file->standard && decl.external && !hostedLinux64()) {
      if (decl.name.starts_with("__vqr_net_resolve_"))
        fail(decl.span, "asynchronous name resolution requires hosted GNU/Linux x86-64 or AArch64", "E290");
      if (!hostedMac64() && decl.name.starts_with("__vqr_process_"))
        fail(decl.span, "process execution requires hosted GNU/Linux or macOS on x86-64 or AArch64", "E290");
    }
    validateCAbi(ret, params, decl.span);
  }
  if (owner && !decl.associated && decl.name == "deinit" && (ret != voidTy || !decl.params.empty() || decl.readOnly))
    fail(decl.span, "deinit must have no arguments and return void");
  if (owner && !decl.associated && decl.name == "copy" && (ret != owner || !decl.params.empty() || !decl.readOnly))
    fail(decl.span, "copy must have no arguments and return Self");
  if (owner && !decl.associated && decl.name == "clone" &&
      (ret != owner && !(ret->kind == Kind::Result && ret->parts[0] == owner)))
    fail(decl.span, "clone must return Self or !Self");
  if (owner && !decl.associated && decl.name == "init" &&
      (decl.readOnly ||
       (ret != voidTy && !(ret->kind == Kind::Result && ret->parts[0] == voidTy))))
    fail(decl.span, "init must return void or !void");
  std::vector<llvm::Type *> args;
  unsigned offset = owner && !decl.associated;
  if (offset) args.push_back(storage(params[0]));
  for (unsigned i = 0; i < decl.params.size(); ++i) {
    if (decl.params[i].comptime) continue;
    auto *t = params[offset + i];
    args.push_back(valueParametersInPlace && inPlaceValueParameter(t)
        ? PointerType::getUnqual(context) : storage(t));
  }
  auto *signature = loweredFunctionType(ret, std::move(args), returnsInPlace);
  bool c = decl.external || decl.exported;
  bool publiclyLinked = c || (options.emit != "exe" && decl.visible && !owner && (!d.file->standard || d.file->package == root));
  bool aggregateC = c && hasAggregateCAbi(ret, params);
  auto linkage = publiclyLinked && !aggregateC ? GlobalValue::ExternalLinkage : GlobalValue::InternalLinkage;
  auto *fn = Function::Create(signature, linkage, c && !aggregateC ? decl.name : "vqr." + instance, *module);
  auto *bridge = aggregateC ? bridgeC(fn, ret, params, d) : nullptr;
  if (decl.comptime && fn->hasLocalLinkage()) fn->addFnAttr("vaqrin.comptime");
  if (decl.external && d.file->standard && d.file->package == "math_ffi")
    fn->addFnAttr("vaqrin.libm");
  fn->setDoesNotThrow();
  if (ret == neverTy) fn->setDoesNotReturn();
  if (c && !aggregateC && extendCNarrowInteger()) {
    if (ret->kind == Kind::Int && ret->bits < 32)
      fn->addRetAttr(ret->sign ? llvm::Attribute::SExt : llvm::Attribute::ZExt);
    for (unsigned i = 0; i < params.size(); ++i)
      if (params[i]->kind == Kind::Int && params[i]->bits < 32)
        fn->addParamAttr(i, params[i]->sign ? llvm::Attribute::SExt : llvm::Attribute::ZExt);
  }
  auto &entry = functions
      .emplace(instance, FunctionEntry{d, ret, params, std::move(substitutions), std::move(values), fn, owner})
      .first->second;
  entry.cBridge = bridge;
  entry.returnsInPlace = returnsInPlace;
  entry.valueParametersInPlace = valueParametersInPlace;
  if (item) {
    entry.generatorItem = item;
    ret->generatorFactory = &entry;
    auto *next = aggregate(Kind::Optional, {item});
    auto *resumeType = FunctionType::get(next->ir, {PointerType::getUnqual(context), boolTy->ir}, false);
    ret->generatorResume = Function::Create(resumeType, GlobalValue::InternalLinkage,
                                            "vqr.resume." + instance, *module);
    ret->generatorResume->setDoesNotThrow();
  }
  return entry;
}

Type *Program::signature(FunctionEntry &entry) {
  if (entry.generatorItem)
    fail(entry.def.decl->nameSpan, "generator factories must be called directly; function values are not supported", "E290");
  if (hasComptimeParameters(*entry.def.decl))
    fail(entry.def.decl->span, "comptime parameters require a direct call");
  if (!entry.def.decl->external && !entry.def.decl->exported && !entry.valueParametersInPlace &&
      std::ranges::any_of(entry.parameters, [&](Type *t) { return inPlaceValueParameter(t); }))
    fail(entry.def.decl->span, "this function uses a direct-only immovable Value signature", "E290");
  auto types = entry.parameters;
  types.push_back(entry.result);
  auto source = borrowParameter(entry.def, entry.parameters, entry.result, false);
  std::vector<unsigned> moveParameters, ownedParameters;
  for (unsigned i = 0; i < entry.def.decl->params.size(); ++i) {
    const auto mode = parameterMode(entry.def.decl->params[i].type);
    if (mode == ParameterMode::Move) moveParameters.push_back(i);
    if (mode == ParameterMode::Owned) ownedParameters.push_back(i);
  }
  return aggregate(Kind::Function, types, source + 1, entry.def.decl->external || entry.def.decl->exported,
                   std::move(moveParameters), entry.def.decl->unsafe, std::move(ownedParameters));
}

void Program::lower(FunctionEntry &entry, bool needBody) {
  if (entry.lowered || entry.lowering) return;
  auto generatorMethod = entry.owner && entry.owner->kind == Kind::Generator;
  // Runtime callees only need their declarations while the generator's
  // concrete layout is being discovered. Delay their bodies so ordinary
  // mutual call recursion never asks LLVM to lay out an opaque frame.
  if (!activeGeneratorLayouts.empty() && !entry.generatorItem && !generatorMethod &&
      !entry.def.decl->external && !entry.def.decl->comptime && !needBody) {
    pendingGeneratorCallees.push_back(&entry);
    return;
  }
  CompileTimings::Scope timer(options.compileTimings, CompileTimings::Lowering);
  entry.lowering = true;
  if (entry.generatorItem) {
    if (activeGeneratorLayouts.size() >= 64)
      fail(entry.def.decl->span, "generator frame layout does not terminate within the instantiation limit", "E230");
    activeGeneratorLayouts.push_back(&entry);
    Body(*this, *entry.def.file, entry.result->generatorResume, voidTy, entry.substitutions)
        .buildGenerator(entry);
    activeGeneratorLayouts.pop_back();
    std::erase_if(deferredStackAlignment, [&](AllocaInst *slot) {
      if (!slot->getAllocatedType()->isSized()) return false;
      slot->setAlignment(module->getDataLayout().getPrefTypeAlign(slot->getAllocatedType()));
      return true;
    });
  } else if (generatorMethod) {
    IRBuilder<> builder(BasicBlock::Create(context, "entry", entry.ir));
    bool closing = entry.def.decl->name == "close";
    auto *item = builder.CreateCall(entry.owner->generatorResume, {entry.ir->getArg(0), builder.getInt1(closing)});
    if (closing) builder.CreateRetVoid();
    else builder.CreateRet(item);
  } else if (!entry.def.decl->external) {
    Body(*this, *entry.def.file, entry.ir, entry.result, entry.substitutions, entry.def.decl->comptime,
         entry.owner).build(entry);
  }
  entry.lowered = true;
  entry.lowering = false;
  if (activeGeneratorLayouts.empty() && !drainingGeneratorCallees) {
    drainingGeneratorCallees = true;
    while (!pendingGeneratorCallees.empty()) {
      auto *pending = pendingGeneratorCallees.front();
      pendingGeneratorCallees.pop_front();
      lower(*pending);
    }
    drainingGeneratorCallees = false;
  }
}

std::pair<Type *, Constant *> Program::evaluate(const Ast &node, const File &file, Type *expected,
                                                const Types &generics, const Constants &values,
                                                const Body *lexicalContext) {
  CompileTimings::Scope timer(options.compileTimings, CompileTimings::Ctfe);
  if (auto n = mathInteger(node, true)) {
    auto *integer = expected && expected->kind == Kind::Int ? expected : this->integer(32, true);
    if ((!expected || expected->kind == Kind::Int) && fits(*n, integer->bits, integer->sign))
      return {integer, ConstantInt::get(integer->ir, n->sextOrTrunc(integer->bits))};
  }
  auto *f = Function::Create(FunctionType::get(llvm::Type::getVoidTy(context), false),
                             GlobalValue::InternalLinkage, "vqr.consteval.probe", *module);
  Body probe(*this, file, f, nullptr, generics, true);
  for (const auto &[name, value] : values)
    probe.bindConstant(name, value.first, value.second, node->span);
  if (lexicalContext) probe.importRuntimeNames(*lexicalContext);
  auto v = probe.expression(node, expected);
  if (v.type == neverTy || v.type == voidTy) fail(node->span, "constant requires a value", "E220");
  auto *value = probe.read(v, node->span);
  auto *eval = Function::Create(FunctionType::get(value->getType(), false), GlobalValue::InternalLinkage,
                                "vqr.consteval", *module);
  probe.ir.CreateRet(value);
  eval->splice(eval->begin(), f);
  f->eraseFromParent();
  if (verifyFunction(*eval, &errs())) fail(node->span, "invalid compile-time function IR", "E900");
  auto *result = interpret(*eval, {}, node->span);
  eval->eraseFromParent();
  return {v.type, result};
}

namespace {

// This declaration-only pass does not construct dummy LLVM types.
// Deferred denotes an unsupported proof obligation, not a Copyable fact.
enum class GenericCopyProof { Proven, Disproven, Missing, Deferred };

bool lacksGenericCopy(GenericCopyProof proof) {
  return proof == GenericCopyProof::Disproven || proof == GenericCopyProof::Missing;
}
using GenericCopyFacts = std::map<std::string, GenericCopyProof>;
using ActiveCopyTypes = std::set<const Decl *>;

bool requiresGenericCopy(const Parameter &generic) {
  if (generic.comptime) return false;
  for (auto constraint = generic.type; constraint; constraint = constraint->tail)
    if (constraint->kind == NodeKind::TypeName &&
        (constraint->text == "Copyable" || numericCapability(constraint->text)) &&
        constraint->children.empty())
      return true;
  return false;
}

void addGenericCopyFacts(GenericCopyFacts &facts, const Decl &decl) {
  for (const auto &generic : decl.generics) {
    if (generic.comptime) {
      facts.erase(generic.name);
      continue;
    }
    // A method's generic parameter shadows the enclosing class parameter.
    facts.insert_or_assign(generic.name, requiresGenericCopy(generic)
        ? GenericCopyProof::Proven : GenericCopyProof::Missing);
  }
}

GenericCopyProof combineCopyProof(GenericCopyProof left, GenericCopyProof right) {
  if (left == GenericCopyProof::Disproven || right == GenericCopyProof::Disproven)
    return GenericCopyProof::Disproven;
  if (left == GenericCopyProof::Missing || right == GenericCopyProof::Missing)
    return GenericCopyProof::Missing;
  if (left == GenericCopyProof::Deferred || right == GenericCopyProof::Deferred)
    return GenericCopyProof::Deferred;
  return GenericCopyProof::Proven;
}

GenericCopyProof proveGenericCopy(Program &program, const File &file, const Ast &type,
                                  const GenericCopyFacts &facts, ActiveCopyTypes &active);

// Resolve the actual standard-library query before using it as a fact.
// Copyable is not established by a spelling match or a user look-alike.
std::optional<std::string> genericCopyQuery(Program &program, const File &file,
                                             const Ast &condition, const GenericCopyFacts &facts) {
  if (!condition || condition->kind != NodeKind::Call || condition->children.size() != 1)
    return {};
  const auto &callee = condition->children.front();
  if (callee->kind != NodeKind::Generic || callee->children.size() != 2) return {};
  const auto &argument = callee->children[1];
  auto target = path(callee->children.front());
  if ((target != "isCopyable" && !target.ends_with(".isCopyable")) ||
      argument->kind != NodeKind::TypeName || !argument->children.empty() ||
      argument->text == "Self" || !facts.contains(argument->text))
    return {};
  auto definitions = program.resolve(file, target, callee->span);
  if (definitions.size() == 1 && definitions.front().file->standard &&
      definitions.front().file->package == "meta" &&
      definitions.front().decl->name == "isCopyable" && definitions.front().decl->comptime)
    return argument->text;
  return {};
}

std::optional<bool> knownGenericCopyCondition(Program &program, const File &file,
                                              const Ast &condition, const GenericCopyFacts &facts) {
  if (!condition) return {};
  if (condition->kind == NodeKind::Boolean) return condition->text == "true";
  if (auto query = genericCopyQuery(program, file, condition, facts)) {
    auto proof = facts.at(*query);
    if (proof == GenericCopyProof::Proven) return true;
    if (proof == GenericCopyProof::Disproven) return false;
  }
  if (condition->kind == NodeKind::Unary && condition->text == "!" &&
      condition->children.size() == 1) {
    auto inner = knownGenericCopyCondition(program, file, condition->children.front(), facts);
    if (inner) return !*inner;
    return {};
  }
  if (condition->kind == NodeKind::Binary && condition->children.size() == 2 &&
      (condition->text == "&&" || condition->text == "||")) {
    auto left = knownGenericCopyCondition(program, file, condition->children[0], facts);
    const bool isAnd = condition->text == "&&";
    if (left && *left != isAnd) return !isAnd;
    auto right = knownGenericCopyCondition(program, file, condition->children[1], facts);
    if (right && *right != isAnd) return !isAnd;
    if (left && right) return isAnd;
  }
  return {};
}

void refineGenericCopyFacts(Program &program, const File &file, const Ast &condition,
                            bool selected, GenericCopyFacts &facts) {
  if (!condition) return;
  if (condition->kind == NodeKind::Unary && condition->text == "!" &&
      condition->children.size() == 1) {
    refineGenericCopyFacts(program, file, condition->children[0], !selected, facts);
    return;
  }
  if (condition->kind == NodeKind::Binary && condition->children.size() == 2 &&
      ((selected && condition->text == "&&") || (!selected && condition->text == "||"))) {
    for (const auto &operand : condition->children)
      refineGenericCopyFacts(program, file, operand, selected, facts);
    return;
  }
  if (condition->kind == NodeKind::Binary && condition->children.size() == 2) {
    const auto &left = condition->children[0];
    const auto &right = condition->children[1];
    const auto &op = condition->text;
    if ((op == "||" && selected) || (op == "&&" && !selected)) {
      // If either operand cannot account for the result, the other must.
      if (knownGenericCopyCondition(program, file, left, facts) == !selected)
        refineGenericCopyFacts(program, file, right, selected, facts);
      else if (knownGenericCopyCondition(program, file, right, facts) == !selected)
        refineGenericCopyFacts(program, file, left, selected, facts);
      return;
    }
  }
  if (auto query = genericCopyQuery(program, file, condition, facts))
    facts[*query] = selected ? GenericCopyProof::Proven : GenericCopyProof::Disproven;
}

bool affectsCopyLayout(const Decl &member) {
  if (member.kind == DeclKind::Field) return true;
  if (member.kind == DeclKind::Function)
    return !member.associated && (member.name == "copy" || member.name == "deinit");
  if (member.kind == DeclKind::Conditional)
    return std::ranges::any_of(member.members, affectsCopyLayout) ||
           std::ranges::any_of(member.otherwise, affectsCopyLayout);
  return false;
}

GenericCopyProof proveNominalCopy(Program &program, const File &file, const Decl &decl,
                                 const GenericCopyFacts &facts, ActiveCopyTypes &active) {
  using Proof = GenericCopyProof;
  if (decl.kind == DeclKind::Interface) return Proof::Disproven;
  const auto mode = program.attribute(decl, "copy");
  if (decl.kind == DeclKind::Class && mode == "disabled") return Proof::Disproven;

  struct LayoutPath {
    GenericCopyFacts facts;
    std::vector<const Decl *> fields;
    bool hasDeinit = false;
    bool hasCopy = false;
    bool validCopy = false;
  };
  // Analyze selected storage and special methods together. A destructor or
  // custom copy can override the answer from fields in its selected branch.
  // Bound the number of alternatives during migration; never turn exhaustion
  // into a successful proof.
  constexpr std::size_t maxPaths = 64;
  std::vector<LayoutPath> paths{{facts, {}, false, false, false}};
  auto collect = [&](auto &&self, const std::vector<Decl> &members,
                     std::vector<LayoutPath> &current) -> bool {
    for (const auto &member : members) {
      if (member.kind == DeclKind::Conditional) {
        if (!affectsCopyLayout(member)) continue;
        std::vector<LayoutPath> next;
        for (const auto &state : current) {
          auto known = knownGenericCopyCondition(program, file, member.body, state.facts);
          for (bool selected : {true, false}) {
            if (known && *known != selected) continue;
            auto branch = state;
            refineGenericCopyFacts(program, file, member.body, selected, branch.facts);
            std::vector<LayoutPath> alternatives{std::move(branch)};
            if (!self(self, selected ? member.members : member.otherwise, alternatives))
              return false;
            if (alternatives.size() > maxPaths - next.size()) return false;
            for (auto &alternative : alternatives) next.push_back(std::move(alternative));
          }
        }
        current = std::move(next);
      } else {
        for (auto &state : current) {
          if (member.kind == DeclKind::Field || member.kind == DeclKind::Variant) {
            state.fields.push_back(&member);
          } else if (member.kind == DeclKind::Function && !member.associated) {
            if (member.name == "deinit") state.hasDeinit = true;
            if (member.name == "copy") {
              state.hasCopy = true;
              state.validCopy |= member.readOnly && member.params.empty() &&
                                 member.generics.empty() && member.type &&
                                 member.type->kind == NodeKind::TypeName &&
                                 member.type->text == "Self" && member.type->children.empty();
            }
          }
        }
      }
    }
    return true;
  };
  if (!collect(collect, decl.members, paths)) return Proof::Deferred;

  auto classify = [&](const LayoutPath &state) {
    if (decl.kind == DeclKind::Class) {
      if (mode == "enable" && state.validCopy) return Proof::Proven;
      if (mode == "enable" && state.hasCopy) return Proof::Deferred;
      if (state.hasDeinit) return Proof::Disproven;
    }
    auto result = Proof::Proven;
    for (const auto *member : state.fields) {
      if (member->kind == DeclKind::Field)
        result = combineCopyProof(result, proveGenericCopy(program, file, member->type, state.facts, active));
      else
        for (const auto &parameter : member->params)
          result = combineCopyProof(result, proveGenericCopy(program, file, parameter.type, state.facts, active));
    }
    return result;
  };
  // All possible layouts must prove Copyable. Disagreement is a deferred
  // obligation (unknown conditions can be correlated); all missing is a
  // definite missing guarantee for this declaration.
  auto result = classify(paths.front());
  for (std::size_t i = 1; i < paths.size(); ++i) {
    auto other = classify(paths[i]);
    if (other == result) continue;
    if (!lacksGenericCopy(result) || !lacksGenericCopy(other)) return Proof::Deferred;
    result = Proof::Missing;
  }
  return result;
}

GenericCopyProof proveGenericCopy(Program &program, const File &file, const Ast &type,
                                  const GenericCopyFacts &facts, ActiveCopyTypes &active) {
  using Proof = GenericCopyProof;
  if (!type) return Proof::Deferred;
  if (type->kind == NodeKind::TypePrefix) {
    const auto &prefix = type->text;
    if (prefix == "?" || prefix == "!")
      return proveGenericCopy(program, file, type->children.front(), facts, active);
    if (prefix == "^" || prefix == "ref#") return Proof::Disproven;
    if (prefix == "*" || prefix == "*const" || prefix == "[]" ||
        prefix == "[]const" || prefix == "ref") return Proof::Proven;
    return Proof::Deferred;
  }
  if (type->kind == NodeKind::TypeArray)
    return proveGenericCopy(program, file, type->children[1], facts, active);
  if (type->kind == NodeKind::TypeTuple ||
      (type->kind == NodeKind::TypeName && program.isCoreTuple(file, type->text))) {
    if (type->children.empty()) return Proof::Deferred;
    auto result = Proof::Proven;
    for (const auto &part : type->children)
      result = combineCopyProof(result, proveGenericCopy(program, file, part, facts, active));
    return result;
  }
  if (type->kind == NodeKind::TypeFunction) return Proof::Proven;
  if (type->kind != NodeKind::TypeName && type->kind != NodeKind::Name) return Proof::Deferred;
  if (type->children.empty()) {
    if (auto fact = facts.find(type->text); fact != facts.end()) return fact->second;
    if (type->text == "Self") return Proof::Deferred;
  }
  auto definitions = program.resolve(file, type->text, type->span);
  if (definitions.empty()) {
    const auto &name = type->text;
    if ((name == "Box" || name == "__vqr_RawStorage") && type->children.size() == 1)
      return Proof::Disproven;
    if (!type->children.empty()) return Proof::Deferred;
    if (name == "bool" || name == "char" || name == "str" || name == "string" ||
        name == "ErrorId" || name == "usize" || name == "isize" || name == "c_int" ||
        name == "c_char" || name == "f32" || name == "f64" || name == "void" || name == "never")
      return Proof::Proven;
    if (name.size() > 1 && (name[0] == 'i' || name[0] == 'u') &&
        std::ranges::all_of(std::string_view(name).substr(1), [](char ch) {
          return ch >= '0' && ch <= '9';
        }))
      return Proof::Proven;
    return Proof::Deferred;
  }
  const auto def = definitions.front();
  const auto &decl = *def.decl;
  if (decl.kind != DeclKind::Alias && decl.kind != DeclKind::Class &&
      decl.kind != DeclKind::Enum && decl.kind != DeclKind::Interface)
    return Proof::Deferred;
  if (decl.generics.size() != type->children.size()) return Proof::Deferred;
  if (active.contains(&decl)) {
    if (decl.kind == DeclKind::Alias)
      fail(type->span, "cyclic type alias '" + decl.name + "'", "E230");
    return Proof::Deferred;
  }
  // Compute actual arguments in the caller's scope before entering the
  // declaration scope. Never infer an actual's proof from a callee bound.
  // In particular, Alias<Alias<T>> is finite and is not an alias cycle.
  GenericCopyFacts substituted;
  for (std::size_t i = 0; i < decl.generics.size(); ++i)
    if (!decl.generics[i].comptime)
      substituted.emplace(decl.generics[i].name,
          proveGenericCopy(program, file, type->children[i], facts, active));
  active.insert(&decl);
  struct RemoveActive {
    ActiveCopyTypes &active;
    const Decl *decl;
    ~RemoveActive() { active.erase(decl); }
  } cleanup{active, &decl};
  if (decl.kind == DeclKind::Alias)
    return proveGenericCopy(program, *def.file, decl.type, substituted, active);
  return proveNominalCopy(program, *def.file, decl, substituted, active);
}

void auditGenericValueType(Program &program, const File &file, const Ast &type,
                           const GenericCopyFacts &facts) {
  if (!type || facts.empty()) return;
  ActiveCopyTypes active;
  if (lacksGenericCopy(proveGenericCopy(program, file, type, facts, active)))
    fail(type->span, "generic Value parameter requires a declared Copyable proof; "
                     "use in, mut, or move as appropriate", "E230");
}

void addValueParameterCopyFacts(Program &program, const File &file, const Decl &decl,
                                GenericCopyFacts &facts) {
  if (facts.empty()) return;
  auto prove = [&](const Ast &type, const GenericCopyFacts &assumptions) {
    ActiveCopyTypes active;
    return proveGenericCopy(program, file, type, assumptions, active);
  };
  bool changed;
  do {
    changed = false;
    for (const auto &parameter : decl.params) {
      if (parameterMode(parameter.type) != ParameterMode::Value) continue;
      if (prove(parameter.type, facts) == GenericCopyProof::Disproven)
        fail(parameter.type->span, "generic Value parameter requires a Copyable type; "
                                  "this parameter type cannot be Copyable", "E230");
      for (auto &[name, proof] : facts) {
        if (proof != GenericCopyProof::Missing) continue;
        // The complete parameter is Copyable by contract. An inner type is
        // also Copyable only if making it non-Copyable disproves the whole.
        auto assumptions = facts;
        assumptions[name] = GenericCopyProof::Disproven;
        if (prove(parameter.type, assumptions) == GenericCopyProof::Disproven) {
          proof = GenericCopyProof::Proven;
          changed = true;
        }
      }
    }
  } while (changed);
}

void auditNestedGenericCopyTypes(Program &program, const File &file, const Ast &type,
                                 const GenericCopyFacts &facts) {
  if (!type || facts.empty()) return;
  if (type->kind == NodeKind::TypeFunction) {
    for (const auto &parameter : type->children) {
      if (parameterMode(parameter) == ParameterMode::Value)
        auditGenericValueType(program, file, parameter, facts);
      auditNestedGenericCopyTypes(program, file, parameter, facts);
    }
    auditNestedGenericCopyTypes(program, file, type->type, facts);
    return;
  }
  if (type->kind == NodeKind::TypeArray) {
    auditNestedGenericCopyTypes(program, file, type->children[1], facts);
    return;
  }
  if (type->kind == NodeKind::TypeName && !type->children.empty()) {
    auto definitions = program.resolve(file, type->text, type->span);
    const Decl *decl = definitions.empty() ? nullptr : definitions.front().decl;
    if (decl && decl->generics.size() == type->children.size()) {
      for (std::size_t i = 0; i < decl->generics.size(); ++i) {
        const auto &generic = decl->generics[i];
        if (generic.comptime) continue;
        const auto &argument = type->children[i];
        if (requiresGenericCopy(generic)) {
          ActiveCopyTypes active;
          if (lacksGenericCopy(proveGenericCopy(program, file, argument, facts, active)))
            fail(argument->span, "generic type argument requires a declared Copyable proof for '" +
                                 generic.name + "'", "E230");
        }
        auditNestedGenericCopyTypes(program, file, argument, facts);
      }
      return;
    }
  }
  if (type->kind == NodeKind::TypePrefix || type->kind == NodeKind::TypeTuple ||
      type->kind == NodeKind::TypeName)
    for (const auto &part : type->children)
      auditNestedGenericCopyTypes(program, file, part, facts);
}


// Visit the type syntax that occurs inside uninstantiated bodies, including
// explicit Lambda parameters, local bindings, allocations and array lengths.
// A runtime if is lowered on both paths; it is not a declaration-level
// comptime member selection and does not establish additional trait facts.
void auditGenericCopyExpression(Program &program, const File &file, const Ast &node,
                                 const GenericCopyFacts &facts) {
  if (!node || facts.empty()) return;
  if (node->kind == NodeKind::TypeName || node->kind == NodeKind::TypePrefix ||
      node->kind == NodeKind::TypeTuple || node->kind == NodeKind::TypeFunction ||
      node->kind == NodeKind::TypeArray) {
    auditNestedGenericCopyTypes(program, file, node, facts);
    if (node->kind == NodeKind::TypeArray)
      auditGenericCopyExpression(program, file, node->children.front(), facts);
    return;
  }
  auditGenericCopyExpression(program, file, node->type, facts);
  for (const auto &parameter : node->parameters) {
    if (node->kind == NodeKind::Lambda && parameter.type &&
        parameterMode(parameter.type) == ParameterMode::Value)
      auditGenericValueType(program, file, parameter.type, facts);
    auditGenericCopyExpression(program, file, parameter.type, facts);
  }
  for (const auto &child : node->children)
    auditGenericCopyExpression(program, file, child, facts);
  auditGenericCopyExpression(program, file, node->tail, facts);
}

// A separate, conservative call-site audit avoids pretending that syntax
// alone implements the compiler's complete overload/type inference engine.
// Shadowed names and unknown actual types are left to semantic lowering.
struct GenericAuditBindings {
  std::map<std::string, Ast> types;
  std::set<std::string> shadowed;
  std::set<std::string> visibleReceivers;

  void add(const std::string &name, const Ast &type = {}) {
    if (name.empty() || name == "_") return;
    if (!types.emplace(name, type).second) shadowed.insert(name);
  }

  bool contains(const std::string &name) const { return types.contains(name); }

  Ast typeOf(const std::string &name) const {
    auto found = types.find(name);
    return found == types.end() || shadowed.contains(name) ? Ast{} : found->second;
  }
};

void collectGenericAuditBindings(const Ast &node, GenericAuditBindings &bindings) {
  if (!node) return;
  if (node->kind == NodeKind::Binding) {
    for (const auto &name : node->names)
      bindings.add(name, node->names.size() == 1 ||
                         (node->text == "var" && node->children.empty() && !node->tail) ? node->type : Ast{});
  } else if (node->kind == NodeKind::PatternName || node->kind == NodeKind::PatternRef ||
             node->kind == NodeKind::PatternMutRef || node->kind == NodeKind::PatternIndirect) {
    bindings.add(node->text);
  } else if (node->kind == NodeKind::ForIn || node->kind == NodeKind::Arm ||
             (node->kind == NodeKind::Binary && node->text == "catch")) {
    for (const auto &name : node->names) bindings.add(name);
  }
  for (const auto &parameter : node->parameters)
    bindings.add(parameter.name, parameter.type);
  for (const auto &child : node->children)
    collectGenericAuditBindings(child, bindings);
  if (node->kind != NodeKind::Binding) collectGenericAuditBindings(node->tail, bindings);
}

struct AuditTypeScope;
struct AuditType {
  Ast node;
  const File &file;
  const GenericCopyFacts &facts;
  const AuditTypeScope *alias = nullptr;
};
struct AuditTypeScope {
  const Decl &declaration;
  AuditType application;
};

GenericCopyFacts auditTypeArguments(Program &program, AuditType type, const Decl &declaration) {
  GenericCopyFacts substituted;
  for (std::size_t i = 0; i < declaration.generics.size(); ++i) {
    ActiveCopyTypes active;
    substituted.emplace(declaration.generics[i].name,
        proveGenericCopy(program, type.file, type.node->children[i], type.facts, active));
  }
  return substituted;
}

// Keep the alias body in its declaring file and each substituted argument in
// its original scope. Matching names in unrelated scopes are not identities.
template <typename Visitor>
void withExpandedAuditType(Program &program, AuditType type, const Visitor &visit, unsigned depth = 0) {
  if (!type.node || depth == 64) return;
  if (type.node->kind == NodeKind::TypeName) {
    if (type.node->children.empty() && type.facts.contains(type.node->text)) {
      if (type.alias) {
        const auto &parameters = type.alias->declaration.generics;
        auto parameter = std::ranges::find(parameters, type.node->text, &Parameter::name);
        if (parameter != parameters.end()) {
          const auto &outer = type.alias->application;
          auto argument = outer.node->children[parameter - parameters.begin()];
          return withExpandedAuditType(program, {argument, outer.file, outer.facts, outer.alias},
                                       visit, depth + 1);
        }
      }
    } else {
      auto definitions = program.resolve(type.file, type.node->text, type.node->span);
      if (definitions.size() == 1 && definitions.front().decl->kind == DeclKind::Alias) {
        const auto &definition = definitions.front();
        const auto &parameters = definition.decl->generics;
        if (parameters.size() != type.node->children.size() ||
            std::ranges::any_of(parameters, &Parameter::comptime))
          return;
        for (auto *scope = type.alias; scope; scope = scope->application.alias)
          if (&scope->declaration == definition.decl) return;
        auto substituted = auditTypeArguments(program, type, *definition.decl);
        AuditTypeScope scope{*definition.decl, type};
        return withExpandedAuditType(program, {definition.decl->type, *definition.file, substituted, &scope},
                                     visit, depth + 1);
      }
    }
  }
  visit(type);
}

using AuditInference = llvm::function_ref<void(const std::string &, AuditType)>;

void inferGenericAuditCopy(Program &program, AuditType formal, AuditType argument,
                           const std::set<std::string> &names, GenericCopyFacts &inferred,
                           bool requireTuple = false, bool expandAliases = false, AuditInference onType = {}) {
  auto compare = [&](AuditType formal, AuditType argument) {
    const auto &pattern = formal.node;
    const auto &actual = argument.node;
    if (requireTuple && (pattern->kind != NodeKind::TypeTuple || actual->kind != NodeKind::TypeTuple))
      return;
    if (!formal.alias && pattern->kind == NodeKind::TypeName && pattern->children.empty() &&
        names.contains(pattern->text)) {
      if (onType) onType(pattern->text, argument);
      ActiveCopyTypes active;
      auto proof = proveGenericCopy(program, argument.file, actual, argument.facts, active);
      auto [it, inserted] = inferred.emplace(pattern->text, proof);
      if (!inserted && it->second != proof)
        it->second = lacksGenericCopy(it->second) && lacksGenericCopy(proof)
            ? GenericCopyProof::Missing : GenericCopyProof::Deferred;
      return;
    }
    if (pattern->kind != actual->kind) return;
    auto infer = [&](const Ast &left, const Ast &right) {
      inferGenericAuditCopy(program, {left, formal.file, formal.facts, formal.alias},
                            {right, argument.file, argument.facts, argument.alias},
                            names, inferred, false, expandAliases, onType);
    };
    if (pattern->kind == NodeKind::TypeArray) {
      infer(pattern->children[1], actual->children[1]);
      return;
    }
    if (pattern->children.size() != actual->children.size()) return;
    if (pattern->kind == NodeKind::TypeName && !pattern->children.empty()) {
      auto left = program.resolve(formal.file, pattern->text, pattern->span);
      auto right = program.resolve(argument.file, actual->text, actual->span);
      if (left.size() != 1 || right.size() != 1 || left[0].decl != right[0].decl) return;
      const auto &decl = *left[0].decl;
      if ((decl.kind != DeclKind::Class && decl.kind != DeclKind::Enum) ||
          decl.generics.size() != pattern->children.size()) return;
      for (std::size_t i = 0; i < decl.generics.size(); ++i)
        if (!decl.generics[i].comptime) infer(pattern->children[i], actual->children[i]);
      return;
    }
    if (pattern->text != actual->text) return;
    if (pattern->kind == NodeKind::TypeFunction) {
      if (pattern->names != actual->names) return;
      infer(pattern->type, actual->type);
    } else if (pattern->kind != NodeKind::TypeTuple && pattern->kind != NodeKind::TypePrefix) {
      return;
    }
    for (std::size_t i = 0; i < pattern->children.size(); ++i)
      infer(pattern->children[i], actual->children[i]);
  };
  if (!formal.node || !argument.node) return;
  if (!expandAliases) return compare(formal, argument);
  withExpandedAuditType(program, formal, [&](AuditType left) {
    withExpandedAuditType(program, argument, [&](AuditType right) { compare(left, right); });
  });
}

Ast genericAuditActual(const Ast &argument, const Ast &parameter,
                       const GenericAuditBindings &bindings) {
  if (!argument || !parameter) return {};
  auto value = argument;
  if (value->kind == NodeKind::Move && value->children.size() == 1)
    value = value->children.front();
  if (value->kind != NodeKind::Name) return {};
  auto actual = bindings.typeOf(value->text);
  if (!actual) return {};
  auto mode = parameterMode(actual);
  // A named borrowed formal has a reference hint. Only unwrap it for
  // another borrowing parameter, as the real inference algorithm does.
  if (mode == ParameterMode::In || mode == ParameterMode::Mut) {
    if (argument->kind != NodeKind::Name ||
        (parameterMode(parameter) != ParameterMode::In &&
         parameterMode(parameter) != ParameterMode::Mut))
      return {};
    actual = actual->children.front();
  } else if (owningParameterMode(mode)) {
    actual = actual->children.front();
  }
  return actual;
}

std::vector<Definition> genericAuditInstanceMethods(Program &program, const File &file, const Ast &callee,
                                                    const GenericCopyFacts &facts,
                                                    const GenericAuditBindings &bindings) {
  if (callee->kind != NodeKind::Member) return {};
  const auto &base = callee->children.front();
  if (base->kind != NodeKind::Name || !bindings.visibleReceivers.contains(base->text)) return {};
  auto syntax = bindings.typeOf(base->text);
  if (!syntax) return {};
  if (parameterMode(syntax) != ParameterMode::Value)
    syntax = syntax->children.front();
  std::vector<Definition> methods;
  withExpandedAuditType(program, {syntax, file, facts}, [&](AuditType resolved) {
    const auto &name = resolved.node;
    if (name->kind != NodeKind::TypeName || name->text == "Self" ||
        (name->children.empty() && resolved.facts.contains(name->text)))
      return;
    auto types = program.resolve(resolved.file, name->text, name->span);
    if (types.size() != 1 || types.front().decl->kind != DeclKind::Class ||
        hasTypePack(*types.front().decl) || types.front().decl->generics.size() != name->children.size())
      return;

    const auto &receiver = types.front();
    auto receiverFacts = auditTypeArguments(program, resolved, *receiver.decl);
    for (const auto &generic : receiver.decl->generics)
      if (generic.comptime) receiverFacts.erase(generic.name);

    auto collect = [&](auto &&self, const std::vector<Decl> &members,
                       const GenericCopyFacts &layoutFacts) -> bool {
      for (const auto &member : members) {
        // Promoted overloads require resolving a different receiver.
        if (member.embed) return false;
        if (member.kind == DeclKind::Conditional) {
          // Match only branches proved by the existing class-layout facts.
          // An unknown guard is not permission to discard an overload.
          auto known = knownGenericCopyCondition(program, *receiver.file, member.body, layoutFacts);
          if (known) {
            if (!self(self, *known ? member.members : member.otherwise, layoutFacts)) return false;
          } else {
            auto yes = layoutFacts, no = layoutFacts;
            refineGenericCopyFacts(program, *receiver.file, member.body, true, yes);
            refineGenericCopyFacts(program, *receiver.file, member.body, false, no);
            if (!self(self, member.members, yes) || !self(self, member.otherwise, no)) return false;
          }
        } else if (member.kind == DeclKind::Function && !member.associated && member.name == callee->text) {
          methods.push_back({receiver.file, &member});
        }
      }
      return true;
    };
    if (!collect(collect, receiver.decl->members, receiverFacts)) methods.clear();
  });
  return methods;
}

void auditGenericCopyCall(Program &program, const File &file, const Ast &call,
                          const GenericCopyFacts &facts, const GenericAuditBindings &bindings,
                          bool implicitReceiver) {
  if (call->children.empty()) return;
  auto callee = call->children.front();
  std::vector<Ast> arguments;
  if (callee->kind == NodeKind::Generic) {
    arguments.assign(callee->children.begin() + 1, callee->children.end());
    callee = callee->children.front();
  }
  auto target = path(callee);
  if (target.empty()) return;
  auto dot = target.find('.');
  auto first = target.substr(0, dot);
  std::vector<Definition> definitions;
  if (bindings.contains(first)) {
    definitions = genericAuditInstanceMethods(program, file, callee, facts, bindings);
  } else {
    if (facts.contains(first)) return;
    // An unqualified call in a method may resolve to an implicit receiver
    // member rather than a package function.
    if (dot == target.npos ? implicitReceiver : program.import(file, first).empty()) return;
    if (dot != target.npos && target.find('.', dot + 1) != target.npos) return;
    definitions = program.resolve(file, target, callee->span);
  }
  bool candidate = false, allMissing = true;
  Span missing = call->span;
  for (const auto &def : definitions) {
    const auto &decl = *def.decl;
    if (decl.kind != DeclKind::Function ||
        decl.params.size() + 1 != call->children.size() ||
        arguments.size() > decl.generics.size())
      continue;
    candidate = true;
    std::set<std::string> inferNames;
    GenericCopyFacts inferred;
    std::map<std::string, Span> inferredSites;
    for (std::size_t i = arguments.size(); i < decl.generics.size(); ++i)
      if (!decl.generics[i].comptime) inferNames.insert(decl.generics[i].name);
    for (std::size_t i = 0; i < decl.params.size() && !inferNames.empty(); ++i) {
      auto pattern = decl.params[i].type;
      auto actual = genericAuditActual(call->children[i + 1], pattern, bindings);
      if (!actual || !pattern) continue;
      if (parameterMode(pattern) != ParameterMode::Value)
        pattern = pattern->children.front();
      inferGenericAuditCopy(program, {pattern, *def.file, facts}, {actual, file, facts}, inferNames, inferred,
                            false, false, [&](const std::string &name, AuditType) {
        inferredSites.try_emplace(name, call->children[i + 1]->span);
      });
    }
    bool missingBound = false;
    for (std::size_t i = 0; i < decl.generics.size(); ++i) {
      const auto &generic = decl.generics[i];
      if (!requiresGenericCopy(generic)) continue;
      auto proof = GenericCopyProof::Deferred;
      if (i < arguments.size()) {
        ActiveCopyTypes active;
        proof = proveGenericCopy(program, file, arguments[i], facts, active);
      } else if (auto it = inferred.find(generic.name); it != inferred.end()) {
        proof = it->second;
      }
      if (lacksGenericCopy(proof)) {
        missingBound = true;
        if (i < arguments.size()) missing = arguments[i]->span;
        else if (auto site = inferredSites.find(generic.name); site != inferredSites.end())
          missing = site->second;
      }
    }
    // Do not choose an overload here. Report only when every arity-
    // compatible candidate is known to lack a Copyable guarantee.
    allMissing &= missingBound;
  }
  if (candidate && allMissing)
    fail(missing, "generic call requires a declared Copyable proof for its type argument", "E230");
}

void auditGenericCopyCalls(Program &program, const File &file, const Ast &node,
                           const GenericCopyFacts &facts, GenericAuditBindings &bindings,
                           bool implicitReceiver) {
  if (!node || facts.empty()) return;
  if (node->kind == NodeKind::Block) {
    std::vector<const std::string *> introduced;
    for (const auto &statement : node->children) {
      auditGenericCopyCalls(program, file, statement, facts, bindings, implicitReceiver);
      if (statement->kind != NodeKind::Binding || !statement->type || statement->tail ||
          (statement->names.size() != 1 && !statement->children.empty()))
        continue;
      for (const auto &name : statement->names)
        if (bindings.typeOf(name) == statement->type && bindings.visibleReceivers.insert(name).second)
          introduced.push_back(&name);
    }
    auditGenericCopyCalls(program, file, node->tail, facts, bindings, implicitReceiver);
    for (auto name : introduced)
      bindings.visibleReceivers.erase(*name);
    return;
  }
  if (node->kind == NodeKind::Lambda) {
    // A lambda has its own parameter scope. Keep capture types deferred.
    auto outer = std::exchange(bindings.visibleReceivers, {});
    for (const auto &parameter : node->parameters)
      if (parameter.type && bindings.typeOf(parameter.name) == parameter.type)
        bindings.visibleReceivers.insert(parameter.name);
    auditGenericCopyCalls(program, file, node->tail, facts, bindings, implicitReceiver);
    bindings.visibleReceivers = std::move(outer);
    return;
  }
  if (node->kind == NodeKind::Call)
    auditGenericCopyCall(program, file, node, facts, bindings, implicitReceiver);
  // A generic class constructor or static receiver also contains an
  // expression-level Generic node rather than a TypeName node.
  if (node->kind == NodeKind::Generic && !node->children.empty()) {
    auto target = path(node->children.front());
    auto dot = target.find('.');
    auto first = target.substr(0, dot);
    if (!target.empty() && !bindings.contains(first) && !facts.contains(first) &&
        (dot == target.npos ? !implicitReceiver :
         !program.import(file, first).empty() && target.find('.', dot + 1) == target.npos)) {
      auto defs = program.resolve(file, target, node->span);
      if (defs.size() == 1 && (defs.front().decl->kind == DeclKind::Class ||
                              defs.front().decl->kind == DeclKind::Enum ||
                              defs.front().decl->kind == DeclKind::Alias)) {
        auto syntax = std::make_shared<Node>();
        syntax->kind = NodeKind::TypeName;
        syntax->span = node->span;
        syntax->text = target;
        syntax->children.assign(node->children.begin() + 1, node->children.end());
        auditNestedGenericCopyTypes(program, file, syntax, facts);
      }
    }
  }
  for (const auto &child : node->children)
    auditGenericCopyCalls(program, file, child, facts, bindings, implicitReceiver);
  auditGenericCopyCalls(program, file, node->tail, facts, bindings, implicitReceiver);
}

void checkGenericBody(Program &program, const File &file, const Decl &decl,
                      const GenericCopyFacts &facts, const Decl *owner) {
  struct BindingType {
    Ast signature;
    Ast dataType;
    ParameterMode passing;
    bool genericAtom;
    bool borrowed = false;
  };
  // The binding environment preserves declared types through fixed aliases.
  // Only direct generic atoms have a callable contract in this pass.
  using Bindings = std::map<std::string, BindingType>;
  Bindings parameters;
  if (facts.empty()) return;
  // Match the lexical precedence used by addGenericCopyFacts. Callable
  // and indexing proofs must see the same symbol as the copy proof.
  auto typeParameter = [&](const Ast &type) -> const Parameter * {
    if (!type || type->kind != NodeKind::TypeName || !type->children.empty()) return nullptr;
    for (auto *scope : {&decl, owner}) {
      if (!scope) continue;
      auto it = std::ranges::find(scope->generics, type->text, &Parameter::name);
      if (it != scope->generics.end()) return it->comptime ? nullptr : &*it;
    }
    return nullptr;
  };
  auto declaredBinding = [&](const Ast &data, ParameterMode passing) {
    auto *generic = typeParameter(data);
    const bool genericAtom = generic != nullptr;
    Ast signature;
    if (genericAtom)
      for (auto bound = generic->type; bound; bound = bound->tail) {
        if (bound->kind != NodeKind::TypeFunction) continue;
        if (signature) fail(bound->span, "a generic type parameter may declare only one callable constraint");
        signature = bound;
      }
    return BindingType{signature, data, passing, genericAtom,
                       passing == ParameterMode::In || passing == ParameterMode::Mut};
  };
  for (const auto &parameter : decl.params) {
    if (parameter.comptime) continue;
    const auto passing = parameterMode(parameter.type);
    const auto &data = passing == ParameterMode::Value ? parameter.type : parameter.type->children.front();
    parameters.emplace(parameter.name, declaredBinding(data, passing));
  }
  const bool genericReturn = decl.borrowSource.empty() && decl.type && decl.type->kind == NodeKind::TypeName &&
      decl.type->children.empty() && facts.contains(decl.type->text);
  using Names = std::set<std::string>;
  Names parameterNames;
  for (const auto &parameter : decl.params) parameterNames.insert(parameter.name);
  auto collectPatternNames = [](auto &&self, const Ast &pattern, Names &names) -> void {
    if (pattern->kind == NodeKind::PatternName || pattern->kind == NodeKind::PatternRef ||
        pattern->kind == NodeKind::PatternMutRef || pattern->kind == NodeKind::PatternIndirect)
      names.insert(pattern->text);
    if (pattern->kind == NodeKind::PatternTuple || pattern->kind == NodeKind::PatternCase)
      for (const auto &part : pattern->children) self(self, part, names);
  };
  auto isTupleType = [&](AuditType type) {
    return type.node->kind == NodeKind::TypeTuple ||
           (type.node->kind == NodeKind::TypeName && !type.node->children.empty() &&
            program.isCoreTuple(type.file, type.node->text));
  };
  // Keep projected structural types only when every substituted component
  // can be expressed in this declaration's type environment.
  auto localType = [&](auto &&self, AuditType type) -> Ast {
    Ast result;
    withExpandedAuditType(program, type, [&](AuditType expanded) {
      const auto &node = expanded.node;
      if (!expanded.alias && &expanded.facts == &facts) {
        result = node;
        return;
      }
      const bool tuple = isTupleType(expanded);
      if (!tuple && node->kind != NodeKind::TypePrefix) return;
      auto structural = std::make_shared<Node>(*node);
      if (tuple) structural->kind = NodeKind::TypeTuple;
      structural->children.clear();
      for (const auto &part : node->children) {
        auto component = self(self, {part, expanded.file, expanded.facts, expanded.alias});
        if (!component) return;
        structural->children.push_back(std::move(component));
      }
      result = std::move(structural);
    });
    return result;
  };
  // Walk a syntactically known place using each member's declared type.
  // Keep the scope frames live until the terminal type has been inspected.
  using PlaceVisitor = llvm::function_ref<void(AuditType, bool)>;
  auto visitPlace = [&](auto &&self, const Ast &place, const Bindings &bindings, PlaceVisitor visit) -> void {
    if (place->kind == NodeKind::Name) {
      if (auto found = bindings.find(place->text); found != bindings.end())
        visit({found->second.dataType, file, facts}, found->second.passing == ParameterMode::In);
      return;
    }
    const bool unwrap = place->kind == NodeKind::Unary &&
                        (place->text == "post!" || place->text == "post?");
    if (place->kind != NodeKind::Member && place->kind != NodeKind::Index && !unwrap) return;
    self(self, place->children.front(), bindings, [&](AuditType base, bool readOnly) {
      withExpandedAuditType(program, base, [&](AuditType type) {
        if (unwrap) {
          if (type.node->kind == NodeKind::TypePrefix &&
              type.node->text == (place->text == "post!" ? "!" : "?"))
            visit({type.node->children.front(), type.file, type.facts, type.alias}, readOnly);
          return;
        }
        if (place->kind == NodeKind::Index) {
          if (type.node->kind == NodeKind::TypeArray) {
            visit({type.node->children[1], type.file, type.facts, type.alias}, readOnly);
          } else if (type.node->kind == NodeKind::TypePrefix &&
                     (type.node->text == "[]" || type.node->text == "[]const")) {
            visit({type.node->children.front(), type.file, type.facts, type.alias},
                  type.node->text == "[]const");
          } else if (!type.alias && &type.facts == &facts && type.node->kind == NodeKind::TypeName &&
                     type.node->children.empty()) {
            auto *generic = typeParameter(type.node);
            if (!generic) return;
            // Inspect only unambiguous, canonical bounds. The element type
            // lives in the declaring scope, even through an imported alias.
            Ast element;
            bool writable = false, ambiguous = false;
            for (auto bound = generic->type; bound; bound = bound->tail) {
              if (bound->kind != NodeKind::TypeName) continue;
              withExpandedAuditType(program, {bound, file, facts}, [&](AuditType contract) {
                if (contract.node->kind != NodeKind::TypeName || contract.node->children.size() != 2) return;
                auto defs = program.resolve(contract.file, contract.node->text, contract.node->span);
                if (defs.size() != 1) return;
                auto access = indexAccess(defs.front());
                if (access == IndexAccess::None) return;
                auto item = localType(localType, {contract.node->children[1], contract.file,
                                                 contract.facts, contract.alias});
                if (!item || (element && element != item &&
                              (item->kind != NodeKind::TypeName || element->kind != NodeKind::TypeName ||
                               !item->children.empty() || !element->children.empty() ||
                               element->text != item->text))) ambiguous = true;
                element = item;
                writable |= access == IndexAccess::Write;
              });
            }
            if (element && !ambiguous) visit({element, file, facts}, readOnly || !writable);
          }
          return;
        }
        if (isTupleType(type)) {
          unsigned index;
          if (!StringRef(place->text).getAsInteger(10, index) && index < type.node->children.size())
            visit({type.node->children[index], type.file, type.facts, type.alias}, readOnly);
          return;
        }
        if (type.node->kind != NodeKind::TypeName ||
            (type.node->children.empty() && type.facts.contains(type.node->text)))
          return;
        auto definitions = program.resolve(type.file, type.node->text, type.node->span);
        if (definitions.size() != 1 || definitions.front().decl->kind != DeclKind::Class) return;
        const auto &definition = definitions.front();
        const auto &record = *definition.decl;
        if (type.node->children.size() != record.generics.size() ||
            std::ranges::any_of(record.generics, &Parameter::comptime) ||
            std::ranges::any_of(record.members, [](const Decl &member) { return member.kind == DeclKind::Conditional; }))
          return;
        auto field = std::ranges::find_if(record.members, [&](const Decl &member) {
          return member.kind == DeclKind::Field && member.visible && member.name == place->text;
        });
        if (field == record.members.end()) return;
        auto substituted = auditTypeArguments(program, type, record);
        AuditTypeScope scope{record, type};
        visit({field->type, *definition.file, substituted, &scope}, readOnly || field->readOnly);
      });
    });
  };
  auto knownPlace = [&](const Ast &place, const Bindings &bindings) -> std::optional<BindingType> {
    if (place->kind == NodeKind::Name) {
      auto found = bindings.find(place->text);
      if (found == bindings.end()) return {};
      auto binding = found->second;
      if (!binding.genericAtom)
        withExpandedAuditType(program, {binding.dataType, file, facts}, [&](AuditType type) {
          if (type.alias || &type.facts != &facts) return;
          auto expanded = declaredBinding(type.node, binding.passing);
          if (!expanded.genericAtom) return;
          expanded.borrowed = binding.borrowed;
          binding = std::move(expanded);
        });
      return binding;
    }
    std::optional<BindingType> result;
    visitPlace(visitPlace, place, bindings, [&](AuditType type, bool readOnly) {
      if (auto syntax = localType(localType, type))
        result = declaredBinding(syntax, readOnly ? ParameterMode::In : ParameterMode::Mut);
    });
    return result;
  };
  auto sameGenericType = [](const BindingType &a, const BindingType &b) {
    return a.genericAtom && b.genericAtom && a.dataType->text == b.dataType->text;
  };
  auto patternBindings = [&](ArrayRef<Ast> patterns, const Ast &subject, const Bindings &outer,
                             Names &hidden, bool diagnose) {
    Bindings common;
    if (!subject) return common;
    const bool transfers = subject->kind == NodeKind::Move;
    const auto &place = transfers ? subject->children.front() : subject;
    bool first = true;
    for (const auto &pattern : patterns) {
      collectPatternNames(collectPatternNames, pattern, hidden);
      Bindings selected;
      auto project = [&](auto &&self, const Ast &pat, AuditType input, bool readOnly) -> void {
        if (pat->kind == NodeKind::PatternName || pat->kind == NodeKind::PatternRef ||
            pat->kind == NodeKind::PatternMutRef) {
          const bool owns = pat->kind == NodeKind::PatternName;
          auto syntax = localType(localType, input);
          if (!syntax) return;
          auto binding = declaredBinding(syntax, owns ? ParameterMode::Move
              : readOnly || pat->kind == NodeKind::PatternRef ? ParameterMode::In : ParameterMode::Mut);
          if (diagnose && binding.genericAtom && owns && !transfers) {
            ActiveCopyTypes active;
            if (lacksGenericCopy(proveGenericCopy(program, file, syntax, facts, active)))
              fail(pat->span, "binding this generic payload by value requires a declared Copyable proof", "E230");
          }
          selected.emplace(pat->text, std::move(binding));
          return;
        }
        withExpandedAuditType(program, input, [&](AuditType type) {
          const auto &node = type.node;
          auto projectParts = [&](const auto &parts, const File &scope, const GenericCopyFacts &proofs,
                                  const AuditTypeScope *alias) {
            if (parts.size() != pat->children.size()) return;
            for (unsigned i = 0; i < parts.size(); ++i)
              self(self, pat->children[i], {parts[i], scope, proofs, alias}, readOnly);
          };
          if (pat->kind == NodeKind::PatternTuple && isTupleType(type))
            return projectParts(node->children, type.file, type.facts, type.alias);
          if (pat->kind != NodeKind::PatternCase) return;
          if (node->kind == NodeKind::TypePrefix && node->text == "?" && pat->text == "some")
            return projectParts(node->children, type.file, type.facts, type.alias);
          const auto dot = pat->text.rfind('.');
          if (dot == std::string::npos || node->kind != NodeKind::TypeName ||
              (node->children.empty() && type.facts.contains(node->text))) return;
          auto enumeration = program.resolve(type.file, node->text, node->span);
          auto qualifier = program.resolve(file, pat->text.substr(0, dot), pat->span);
          if (enumeration.size() != 1 || qualifier.size() != 1 ||
              enumeration.front().decl != qualifier.front().decl) return;
          const auto &definition = enumeration.front();
          const auto &record = *definition.decl;
          if (record.kind != DeclKind::Enum || record.generics.size() != node->children.size() ||
              std::ranges::any_of(record.generics, &Parameter::comptime)) return;
          auto variant = std::ranges::find_if(record.members, [&](const Decl &member) {
            return member.kind == DeclKind::Variant && member.name == pat->text.substr(dot + 1);
          });
          if (variant == record.members.end() || variant->params.size() != pat->children.size()) return;
          auto substituted = auditTypeArguments(program, type, record);
          AuditTypeScope scope{record, type};
          for (unsigned i = 0; i < variant->params.size(); ++i)
            self(self, pat->children[i], {variant->params[i].type, *definition.file, substituted, &scope}, readOnly);
        });
      };
      visitPlace(visitPlace, place, outer, [&](AuditType type, bool readOnly) {
        project(project, pattern, type, readOnly);
      });
      if (first) {
        common = std::move(selected);
        first = false;
      } else {
        std::erase_if(common, [&](const auto &item) {
          auto other = selected.find(item.first);
          return other == selected.end() || other->second.passing != item.second.passing ||
                 !(other->second.dataType == item.second.dataType || sameGenericType(other->second, item.second));
        });
      }
    }
    return common;
  };
  auto enterPattern = [&](const Ast &arm, const Ast &subject, Bindings &scope, Names &hidden, bool diagnose) {
    auto projected = patternBindings(arm->children, subject, scope, hidden, diagnose);
    for (const auto &name : hidden) scope.erase(name);
    scope.merge(projected);
  };
  auto tupleSyntax = [&](const Ast &node, const Names &hidden) -> Ast {
    if (node->kind == NodeKind::Tuple) return node;
    if (node->kind != NodeKind::Call) return {};
    auto callee = node->children.front();
    auto generic = callee->kind == NodeKind::Generic ? callee : Ast{};
    if (generic) callee = generic->children.front();
    auto target = path(callee);
    if (hidden.contains(target.substr(0, target.find('.'))) || !program.isCoreTuple(file, target)) return {};
    auto tuple = std::make_shared<Node>();
    tuple->kind = NodeKind::Tuple;
    tuple->span = node->span;
    tuple->children.assign(node->children.begin()+1, node->children.end());
    if (generic) {
      tuple->type = std::make_shared<Node>();
      tuple->type->kind = NodeKind::TypeTuple;
      tuple->type->span = generic->span;
      tuple->type->children.assign(generic->children.begin()+1, generic->children.end());
    }
    return tuple;
  };
  auto introduceBinding = [&](const Ast &statement, Bindings &scope, const Names &hidden,
                              const auto &knownValue, bool diagnose) {
    std::optional<BindingType> binding;
    if (statement->tail && statement->tail->kind == NodeKind::PatternTuple && !statement->children.empty()) {
      Names hidden;
      auto projected = patternBindings(ArrayRef<Ast>(statement->tail), statement->children.front(),
                                       scope, hidden, diagnose);
      for (const auto &name : hidden) scope.erase(name);
      if (statement->text == "const")
        for (auto &[_, item] : projected) item.passing = ParameterMode::In;
      scope.merge(projected);
      return;
    }
    if (statement->text == "var" && statement->type && statement->children.empty() &&
        !statement->tail && statement->names.size() > 1) {
      for (const auto &name : statement->names) {
        scope.erase(name);
        scope.emplace(name, declaredBinding(statement->type, ParameterMode::Move));
      }
      return;
    }
    if (!statement->tail && statement->names.size() == 1 && statement->text != "comptime") {
      const bool fixed = statement->text == "ref" || statement->text == "ref#";
      const auto owned = statement->text == "const" ? ParameterMode::In : ParameterMode::Move;
      if (!fixed && statement->type) {
        binding = declaredBinding(statement->type, owned);
      } else if (!statement->children.empty()) {
        auto source = statement->children.front();
        if (!fixed && source->kind == NodeKind::Move) source = source->children.front();
        binding = fixed ? knownPlace(source, scope) : knownValue(knownValue, source, scope, hidden);
        if (binding) {
          binding->borrowed = fixed;
          if (!fixed)
            binding->passing = owned;
          else
            binding->passing = statement->text == "ref" || binding->passing == ParameterMode::In
                ? ParameterMode::In : ParameterMode::Mut;
        }
      }
    }
    for (const auto &name : statement->names) scope.erase(name);
    if (binding) scope.emplace(statement->names.front(), std::move(*binding));
  };
  auto knownValue = [&](auto &&self, const Ast &node, const Bindings &bindings, const Names &hidden)
      -> std::optional<BindingType> {
    if (!node) return {};
    if (auto tuple = tupleSyntax(node, hidden)) {
      if (tuple->type) return declaredBinding(tuple->type, ParameterMode::Move);
      auto type = std::make_shared<Node>();
      type->kind = NodeKind::TypeTuple;
      type->span = node->span;
      for (const auto &element : tuple->children) {
        const auto &input = element->kind == NodeKind::Move ? element->children.front() : element;
        auto part = self(self, input, bindings, hidden);
        if (!part) return {};
        type->children.push_back(part->dataType);
      }
      return declaredBinding(type, ParameterMode::Move);
    }
    if (node->kind == NodeKind::Block) {
      auto scope = bindings;
      auto lexical = hidden;
      for (const auto &statement : node->children) {
        if (statement->kind == NodeKind::Binding) {
          introduceBinding(statement, scope, lexical, self, false);
          lexical.insert(statement->names.begin(), statement->names.end());
        } else if (statement->kind != NodeKind::Assign || statement->text != "=") {
          return {};
        }
        // Assignment cannot change the type of an existing binding. Its
        // ownership and copy requirements are checked by the body walk.
      }
      return self(self, node->tail, scope, lexical);
    }
    if (node->kind == NodeKind::If || node->kind == NodeKind::Switch) {
      std::optional<BindingType> result;
      for (const auto &branch : llvm::drop_begin(node->children)) {
        auto scope = bindings;
        auto lexical = hidden;
        Ast tail = branch;
        if (branch && branch->kind == NodeKind::Arm) {
          Names names(branch->names.begin(), branch->names.end());
          enterPattern(branch, node->children.front(), scope, names, false);
          lexical.insert(names.begin(), names.end());
          tail = branch->tail;
        }
        auto value = self(self, tail, scope, lexical);
        // A mixed or unknown arm does not establish one generic identity.
        if (!value || !value->genericAtom ||
            (result && !sameGenericType(*result, *value)))
          return {};
        result = std::move(value);
      }
      return result;
    }
    return knownPlace(node, bindings);
  };
  auto checkForwardedContracts = [&](const Ast &call, const Names &shadowed, const Bindings &bindings,
                                     bool hasReceiver) {
    auto callee = call->children.front();
    const auto explicitTypes = callee->kind == NodeKind::Generic ? callee : Ast{};
    if (explicitTypes) callee = callee->children.front();
    const auto target = path(callee);
    if (target.empty()) return;
    const auto dot = target.find('.');
    const auto first = target.substr(0, dot);
    if (shadowed.contains(first))
      return;
    if (dot == target.npos ? hasReceiver
                          : program.import(file, first).empty() || target.find('.', dot + 1) != target.npos)
      return;

    struct MissingContract {
      Span span;
      bool copy;
    };
    std::optional<MissingContract> missing;
    const auto explicitCount = explicitTypes ? explicitTypes->children.size() - 1 : 0;
    auto genericType = [](const Ast &type, const std::vector<Parameter> &generics) -> const Parameter * {
      if (!type || type->kind != NodeKind::TypeName || !type->children.empty()) return nullptr;
      auto parameter = std::ranges::find(generics, type->text, &Parameter::name);
      return parameter != generics.end() && !parameter->comptime ? &*parameter : nullptr;
    };
    auto callableBound = [](const Parameter &parameter) {
      for (auto bound = parameter.type; bound; bound = bound->tail)
        if (bound->kind == NodeKind::TypeFunction) return true;
      return false;
    };
    // A forwarded pack does not have a known argument count yet. Do not
    // conflate the one expansion node with one concrete argument.
    if (call->children.back()->kind == NodeKind::PackExpansion ||
        (explicitTypes && explicitTypes->children.back()->kind == NodeKind::PackExpansion)) return;
    const auto arity = call->children.size() - 1;
    for (auto def : program.resolve(file, target, callee->span)) {
      if (def.decl->kind != DeclKind::Function || !acceptsArity(*def.decl, arity)) continue;
      if (hasValuePack(*def.decl) || hasTypePack(*def.decl)) {
        const auto fixed = def.decl->generics.size() - (hasTypePack(*def.decl) ? 1 : 0);
        // Use the same specialized formals as invoke. A tuple-inferred
        // standalone pack still needs the concrete argument layout.
        if (!hasValuePack(*def.decl) && explicitCount <= fixed) return;
        def = program.specializePacks(def, arity, explicitCount > fixed ? explicitCount - fixed : 0);
      }
      const auto &destination = *def.decl;
      if (explicitCount > destination.generics.size()) continue;
      std::optional<MissingContract> candidateMissing;
      auto checkCopy = [&](const Parameter &parameter, ParameterMode mode, const Ast &source, Span where) {
        if (mode != ParameterMode::Value && !requiresGenericCopy(parameter)) return;
        ActiveCopyTypes active;
        if (lacksGenericCopy(proveGenericCopy(program, file, source, facts, active)))
          candidateMissing = MissingContract{where, true};
      };
      // Explicit constraints apply even when the type does not occur
      // in a value parameter (factories and type-only tail packs).
      for (std::size_t i = 0; i < explicitCount; ++i) {
        const auto &argument = explicitTypes->children[i + 1];
        auto *source = typeParameter(argument);
        if (!source || destination.generics[i].comptime) continue;
        const auto &parameter = destination.generics[i];
        checkCopy(parameter, ParameterMode::In, argument, argument->span);
        if (callableBound(parameter) && !callableBound(*source))
          candidateMissing = MissingContract{argument->span, false};
      }
      std::set<std::string> inferNames;
      for (std::size_t i = explicitCount; i < destination.generics.size(); ++i)
        if (!destination.generics[i].comptime) inferNames.insert(destination.generics[i].name);
      GenericCopyFacts inferred, formalFacts;
      addGenericCopyFacts(formalFacts, destination);
      bool modeCompatible = true;
      for (std::size_t i = 0; i < destination.params.size(); ++i) {
        const auto &syntax = call->children[i + 1];
        const auto &type = destination.params[i].type;
        const auto mode = parameterMode(type);
        if (!argumentModeMatches(syntax, mode)) {
          modeCompatible = false;
          break;
        }
        const auto &formal = mode == ParameterMode::Value ? type : type->children.front();
        const auto &arg = argumentExpression(syntax);
        if (!inferNames.empty() && (mode == ParameterMode::In || mode == ParameterMode::Mut)) {
          visitPlace(visitPlace, arg, bindings, [&](AuditType actual, bool) {
            inferGenericAuditCopy(program, {formal, *def.file, formalFacts}, actual,
                                  inferNames, inferred, false, true,
                                  [&](const std::string &name, AuditType inferredType) {
              if (inferredType.alias || &inferredType.facts != &facts) return;
              auto source = declaredBinding(inferredType.node, ParameterMode::In);
              auto parameter = std::ranges::find(destination.generics, name, &Parameter::name);
              if (source.genericAtom && !source.signature && callableBound(*parameter))
                candidateMissing = MissingContract{arg->span, false};
            });
          });
        }
        const auto *parameter = genericType(formal, destination.generics);
        const bool copiesOwnedPlace = mode == ParameterMode::Owned && arg->kind != NodeKind::Move &&
                                     bool(knownPlace(arg, bindings));
        const auto copyMode = copiesOwnedPlace ? ParameterMode::Value : mode;
        if (copiesOwnedPlace) {
          auto input = knownPlace(arg, bindings);
          ActiveCopyTypes active;
          if (input && lacksGenericCopy(proveGenericCopy(program, file, input->dataType, facts, active)))
            candidateMissing = MissingContract{arg->span, true};
        }
        if (!parameter || (copyMode != ParameterMode::Value && !callableBound(*parameter) &&
                           !requiresGenericCopy(*parameter))) continue;
        const auto index = static_cast<std::size_t>(parameter - destination.generics.data());
        if (index < explicitCount) {
          const auto &typeArgument = explicitTypes->children[index + 1];
          const auto *source = typeParameter(typeArgument);
          checkCopy(*parameter, copyMode, typeArgument, typeArgument->span);
          if (callableBound(*parameter) && source && !callableBound(*source))
            candidateMissing = MissingContract{arg->span, false};
          continue;
        }
        const auto &source = arg->kind == NodeKind::Move ? arg->children.front() : arg;
        if (auto known = knownValue(knownValue, source, bindings, shadowed); known && known->genericAtom) {
          checkCopy(*parameter, copyMode, known->dataType, source->span);
          if (callableBound(*parameter) && !known->signature)
            candidateMissing = MissingContract{source->span, false};
        }
      }
      if (!modeCompatible) continue;
      for (const auto &parameter : destination.generics)
        if (requiresGenericCopy(parameter))
          if (auto proof = inferred.find(parameter.name); proof != inferred.end() && lacksGenericCopy(proof->second))
            candidateMissing = MissingContract{call->span, true};
      // This pass does not resolve overloads. Leave any candidate whose
      // capability requirements are not provably missing to instantiation.
      if (!candidateMissing) return;
      missing = candidateMissing;
    }
    if (missing)
      fail(missing->span, missing->copy ? "generic call requires a declared Copyable proof for the forwarded type"
                                       : "generic call requires a declared callable constraint on the forwarded type",
           "E230");
  };
  bool unsafe = decl.unsafe;
  bool hasReceiver = owner != nullptr;
  Ast activeReturn = decl.type;
  bool valueReturn = genericReturn;
  auto walk = [&](auto &&self, const Ast &node, const Names &shadowed, const Bindings &bindings,
                  bool valueUse = false, const Ast &expected = {}) -> void {
    if (!node) return;
    if (node->kind == NodeKind::Lambda) {
      Names lexical;
      Bindings captured;
      for (const auto &capture : node->children) {
        const bool reference = capture->kind == NodeKind::Unary;
        const bool moved = capture->kind == NodeKind::Move;
        const auto &source = reference || moved ? capture->children.front() : capture;
        lexical.insert(source->text);
        self(self, capture, shadowed, bindings, !reference && !moved);
        if (auto input = knownPlace(source, bindings)) {
          const bool readOnly = input->passing == ParameterMode::In;
          input->borrowed = reference;
          input->passing = readOnly || (reference && capture->text == "ref")
              ? ParameterMode::In : reference ? ParameterMode::Mut : ParameterMode::Move;
          captured.emplace(source->text, std::move(*input));
        }
      }
      const bool contextual = expected && expected->kind == NodeKind::TypeFunction &&
                              expected->children.size() == node->parameters.size();
      for (std::size_t i = 0; i < node->parameters.size(); ++i) {
        const auto &param = node->parameters[i];
        lexical.insert(param.name);
        captured.erase(param.name);
        const auto type = param.type ? param.type : contextual ? expected->children[i] : Ast{};
        if (!type) continue;
        const auto mode = parameterMode(type);
        captured.emplace(param.name, declaredBinding(mode == ParameterMode::Value ? type : type->children.front(), mode));
      }
      llvm::SaveAndRestore permission(unsafe, false);
      llvm::SaveAndRestore receiver(hasReceiver, false);
      llvm::SaveAndRestore result(activeReturn, node->type ? node->type : contextual ? expected->type : Ast{});
      llvm::SaveAndRestore copyResult(valueReturn, true);
      self(self, node->tail, lexical, captured, valueReturn, activeReturn);
      return;
    }
    if (valueUse && (node->kind == NodeKind::Name || node->kind == NodeKind::Member ||
                     node->kind == NodeKind::Index || node->kind == NodeKind::Switch)) {
      auto known = knownValue(knownValue, node, bindings, shadowed);
      if (known && known->genericAtom) {
        ActiveCopyTypes active;
        if (lacksGenericCopy(proveGenericCopy(program, file, known->dataType, facts, active)))
          fail(node->span, "reading this generic place by value requires a declared Copyable proof", "E230");
      }
      if (node->kind == NodeKind::Name) return;
    }
    if (node->kind == NodeKind::Assign && node->text == "=") {
      const auto &target = node->children[0];
      const auto &source = node->children[1];
      if (auto location = knownPlace(target, bindings); location && location->passing != ParameterMode::In)
        if (auto value = knownValue(knownValue, source, bindings, shadowed); value && sameGenericType(*location, *value)) {
          ActiveCopyTypes active;
          if (lacksGenericCopy(proveGenericCopy(program, file, value->dataType, facts, active)))
            fail(source->span, "assigning this generic place by value requires a declared Copyable proof", "E230");
        }
    }
    if (node->kind == NodeKind::Move) {
      const auto &source = node->children.front();
      if (auto binding = knownPlace(source, bindings); binding && binding->genericAtom &&
          (binding->borrowed || binding->passing == ParameterMode::In))
        fail(node->span, "move requires a complete writable owning binding", "E230");
    }
    if (node->kind == NodeKind::Binding) {
      if (!node->children.empty())
        self(self, node->children.front(), shadowed, bindings,
             node->text != "ref" && node->text != "ref#", node->type);
      return;
    }
    if (auto tuple = tupleSyntax(node, shadowed)) {
      auto context = tuple->type ? tuple->type : expected;
      for (std::size_t i = 0; i < tuple->children.size(); ++i) {
        const auto item = context && (context->kind == NodeKind::TypeTuple || program.isCoreTuple(file, context->text)) && context->children.size() == tuple->children.size()
                            ? context->children[i] : Ast{};
        self(self, tuple->children[i], shadowed, bindings, true, item);
      }
      return;
    }
    if (node->kind == NodeKind::If || node->kind == NodeKind::Switch) {
      self(self, node->children.front(), shadowed, bindings);
      for (const auto &branch : llvm::drop_begin(node->children)) {
        if (!branch || branch->kind != NodeKind::Arm) {
          self(self, branch, shadowed, bindings, valueUse, expected);
          continue;
        }
        for (const auto &pattern : branch->children) self(self, pattern, shadowed, bindings);
        Names hidden(branch->names.begin(), branch->names.end());
        auto scope = bindings;
        enterPattern(branch, node->children.front(), scope, hidden, true);
        auto lexical = shadowed;
        lexical.insert(hidden.begin(), hidden.end());
        self(self, branch->tail, lexical, scope, valueUse, expected);
      }
      return;
    }
    llvm::SaveAndRestore permission(unsafe, unsafe || node->kind == NodeKind::Unsafe);
    if (node->kind == NodeKind::Block) {
      auto lexical = shadowed;
      auto receivers = bindings;
      for (const auto &statement : node->children) {
        self(self, statement, lexical, receivers);
        if (statement->kind != NodeKind::Binding) continue;
        introduceBinding(statement, receivers, lexical, knownValue, true);
        lexical.insert(statement->names.begin(), statement->names.end());
      }
      self(self, node->tail, lexical, receivers, valueUse, expected);
      return;
    }
    if (node->kind == NodeKind::Return) {
      if (!node->children.empty())
        self(self, node->children.front(), shadowed, bindings, valueReturn, activeReturn);
      return;
    }
    if (node->kind == NodeKind::ForIn || node->kind == NodeKind::For) {
      auto lexical = shadowed;
      self(self, node->children.front(), lexical, bindings);
      if (node->kind == NodeKind::ForIn)
        lexical.insert(node->names.begin(), node->names.end());
      else if (auto init = node->children.front(); init && init->kind == NodeKind::Binding)
        lexical.insert(init->names.begin(), init->names.end());
      auto receivers = bindings;
      if (node->kind == NodeKind::ForIn) {
        for (const auto &name : node->names) receivers.erase(name);
        visitPlace(visitPlace, node->children.front(), bindings, [&](AuditType type, bool readOnly) {
          withExpandedAuditType(program, type, [&](AuditType collection) {
            const auto &syntax = collection.node;
            const bool array = syntax->kind == NodeKind::TypeArray;
            const bool slice = syntax->kind == NodeKind::TypePrefix &&
                               (syntax->text == "[]" || syntax->text == "[]const");
            if (!array && !slice) return;
            const auto mode = node->iterationBinding == IterationBinding::Value ? ParameterMode::Move
                : node->iterationBinding == IterationBinding::Shared ||
                  (array ? readOnly : syntax->text == "[]const") ? ParameterMode::In : ParameterMode::Mut;
            auto element = localType(localType, {syntax->children[array ? 1 : 0], collection.file,
                                                collection.facts, collection.alias});
            if (!element || node->names.size() != 1 || node->names.front() == "_") return;
            auto item = declaredBinding(element, mode);
            if (item.genericAtom && mode == ParameterMode::Move) {
              ActiveCopyTypes active;
              if (lacksGenericCopy(proveGenericCopy(program, file, element, facts, active)))
                fail(node->bindingSpans.front(),
                     "iterating this generic element by value requires a declared Copyable proof", "E230");
            }
            receivers.emplace(node->names.front(), std::move(item));
          });
        });
      } else if (auto init = node->children.front(); init && init->kind == NodeKind::Binding) {
        introduceBinding(init, receivers, shadowed, knownValue, true);
      }
      for (std::size_t i = 1; i < node->children.size(); ++i)
        self(self, node->children[i], lexical, receivers);
      return;
    }
    if (node->kind == NodeKind::Arm) {
      Names hidden(node->names.begin(), node->names.end());
      for (const auto &part : node->children) {
        self(self, part, shadowed, bindings);
        collectPatternNames(collectPatternNames, part, hidden);
      }
      auto lexical = shadowed;
      lexical.insert(hidden.begin(), hidden.end());
      auto receivers = bindings;
      for (const auto &name : hidden) receivers.erase(name);
      self(self, node->tail, lexical, receivers, valueUse, expected);
      return;
    }
    if (node->kind == NodeKind::Binary && (node->text == "catch" || node->text == "orelse")) {
      self(self, node->children.front(), shadowed, bindings, valueUse, expected);
      auto lexical = shadowed;
      auto receivers = bindings;
      for (const auto &name : node->names) {
        lexical.insert(name);
        receivers.erase(name);
      }
      self(self, node->children.back(), lexical, receivers, valueUse, expected);
      return;
    }
    if (node->kind == NodeKind::Call) {
      checkForwardedContracts(node, shadowed, bindings, hasReceiver);
      auto callee = node->children.front();
      const bool consumes = callee->kind == NodeKind::Move;
      if (consumes) callee = callee->children.front();
      if (auto receiver = knownPlace(callee, bindings); receiver && receiver->genericAtom) {
        const auto &signature = receiver->signature;
        const auto passing = receiver->passing;
        if (!signature)
          fail(callee->span, "generic call requires a declared callable constraint", "E230");
        if (signature->text.starts_with("unsafe") && !unsafe)
          fail(node->span, "invoking this callable constraint requires unsafe", "E240");
        if (node->text == "#" && signature->callableReceiver != ParameterMode::Mut)
          fail(node->span, "'#' requires a writable callable constraint", "E230");
        if (signature->children.size() + 1 != node->children.size())
          fail(node->span, "argument count does not match the callable constraint");
        if (signature->callableReceiver == ParameterMode::Move) {
          if (!consumes) fail(node->span, "a consuming callable constraint requires '(move callback)(...)'", "E230");
          if (receiver->borrowed || passing == ParameterMode::In)
            fail(node->span, "a consuming callable requires an owning parameter", "E230");
        } else {
          if (consumes) fail(node->span, "a consuming call requires a consuming callable constraint", "E230");
          if (signature->callableReceiver == ParameterMode::Mut && passing == ParameterMode::In)
            fail(node->span, "a mutable callable requires a writable receiver", "E230");
          if (signature->callableReceiver == ParameterMode::Mut && node->text != "#")
            fail(node->span, "a writable callable constraint requires '#'", "E230");
        }
        for (std::size_t i = 0; i < signature->children.size(); ++i) {
          const auto &syntax = node->children[i + 1];
          const auto mode = parameterMode(signature->children[i]);
          if (!argumentModeMatches(syntax, mode)) rejectArgumentMode(syntax);
          const auto &argument = argumentExpression(syntax);
          if ((mode == ParameterMode::In || mode == ParameterMode::Mut) && argument->kind == NodeKind::Move)
            fail(argument->span, "a callable borrow parameter does not consume its argument", "E230");
          if (mode == ParameterMode::Value || (mode == ParameterMode::Owned && argument->kind != NodeKind::Move))
            self(self, argument, shadowed, bindings, true,
                 mode == ParameterMode::Owned ? signature->children[i]->children.front() : signature->children[i]);
          auto input = knownPlace(argument, bindings);
          if (!input) continue;
          if (mode == ParameterMode::Mut && input->passing == ParameterMode::In)
            fail(argument->span, "a mutable callable parameter requires a writable argument", "E230");
          if (mode == ParameterMode::Move && argument->kind == NodeKind::Name)
            fail(argument->span, "a callable move parameter requires an explicit move of a named argument", "E230");
        }
      }
    }
    for (const auto &child : node->children)
      if (child) self(self, child, shadowed, bindings);
    self(self, node->tail, shadowed, bindings);
  };
  walk(walk, decl.body, parameterNames, parameters, genericReturn, decl.type);
}

// Check the lexical identity of packs before arity specialization. This
// is deliberately independent of LLVM lowering and runs for unused bodies.
void auditValuePackUses(Program &program, const File &file, const Decl &decl,
                        const GenericCopyFacts &facts) {
  struct PackBinding {
    Ast element;
    ParameterMode mode;
    bool whole;
  };
  using Scope = std::map<std::string, PackBinding>;
  Scope initial;
  const auto *types = hasTypePack(decl) ? &decl.generics.back() : nullptr;
  // Validate even unused declarations before specialization erases the
  // expansions. Only the paired value parameter can use the bare pack.
  auto checkTypes = [&](auto &&self, const Ast &node) -> void {
    if (!node) return;
    if (node->kind == NodeKind::PackExpansion && node->text == "type") {
      if (!types || node->children.front()->text != types->name)
        fail(node->span, "type expansion requires a declared type pack", "E230");
      return;
    }
    if (types && node->kind == NodeKind::TypeName && node->text == types->name)
      fail(node->span, "a type pack requires explicit expansion", "E230");
    for (const auto &child : node->children) self(self, child);
    for (const auto &param : node->parameters) self(self, param.type);
    self(self, node->type);
    self(self, node->tail);
  };
  checkTypes(checkTypes, decl.type);
  checkTypes(checkTypes, decl.body);
  for (const auto &param : decl.params)
    if (!types || !param.pack) checkTypes(checkTypes, param.type);
  for (const auto &generic : decl.generics) checkTypes(checkTypes, generic.type);
  if (hasValuePack(decl)) {
    const auto &pack = decl.params.back();
    const auto mode = parameterMode(pack.type);
    initial.emplace(pack.name, PackBinding{
        mode == ParameterMode::Value ? pack.type : pack.type->children.front(), mode, true});
  }
  auto lookup = [](const Ast &node, const Scope &scope) -> const PackBinding * {
    if (!node || node->kind != NodeKind::Name) return nullptr;
    auto it = scope.find(node->text);
    return it == scope.end() ? nullptr : &it->second;
  };
  auto shadow = [](Scope &scope, const std::vector<std::string> &names) {
    for (const auto &name : names) scope.erase(name);
  };
  auto hidePattern = [](auto &&self, const Ast &pattern, Scope &scope) -> void {
    if (!pattern) return;
    if (pattern->kind == NodeKind::PatternName || pattern->kind == NodeKind::PatternRef ||
        pattern->kind == NodeKind::PatternMutRef || pattern->kind == NodeKind::PatternIndirect)
      scope.erase(pattern->text);
    if (pattern->kind == NodeKind::PatternTuple || pattern->kind == NodeKind::PatternCase)
      for (const auto &part : pattern->children) self(self, part, scope);
  };
  auto borrowed = [](ParameterMode mode) {
    return mode == ParameterMode::In || mode == ParameterMode::Mut;
  };
  auto requireAvailable = [](Span span, bool deferred) {
    if (deferred) fail(span, "a value pack cannot be captured by a deferred block", "E290");
  };
  auto expansion = [&](const Ast &node, const Scope &scope, bool deferred) {
    const auto &argument = node->children.front();
    auto target = argumentExpression(argument);
    const bool moving = target->kind == NodeKind::Move;
    if (moving) target = target->children.front();
    const auto *pack = lookup(target, scope);
    if (!pack || !pack->whole) fail(node->span, "pack expansion requires a value pack", "E230");
    requireAvailable(node->span, deferred);
    if (moving && borrowed(pack->mode))
      fail(node->span, "cannot move from a borrowed value pack", "E230");
    if (argumentMode(argument) == ParameterMode::Mut && pack->mode == ParameterMode::In)
      fail(node->span, "writable expansion requires a writable value pack", "E230");
  };
  auto walk = [&](auto &&self, const Ast &node, const Scope &scope, bool deferred = false) -> void {
    if (!node) return;
    if (node->kind == NodeKind::Name) {
      if (const auto *binding = lookup(node, scope); binding && binding->whole) {
        requireAvailable(node->span, deferred);
        fail(node->span, "value pack is not a value; use iteration or expansion", "E230");
      }
      return;
    }
    if (node->kind == NodeKind::PackExpansion && node->text == "type") return;
    if (node->kind == NodeKind::PackExpansion)
      fail(node->span, "pack expansion is only permitted as the final argument", "E230");
    if (node->kind == NodeKind::Move) {
      if (const auto *binding = lookup(node->children.front(), scope);
          binding && !binding->whole && borrowed(binding->mode))
        fail(node->span, "cannot move from a borrowed pack element", "E230");
    }
    if (node->kind == NodeKind::Drop) {
      if (auto binding = scope.find(node->text); binding != scope.end()) {
        if (binding->second.whole) fail(node->span, "value pack is not a value; use iteration or expansion", "E230");
        if (borrowed(binding->second.mode)) fail(node->span, "cannot drop a borrowed pack element", "E230");
      }
      return;
    }
    if (node->kind == NodeKind::Lambda) {
      for (const auto &capture : node->children) {
        auto name = capture->kind == NodeKind::Name ? capture : capture->children.front();
        if (const auto *binding = lookup(name, scope); binding && binding->whole)
          fail(capture->span, "a value pack cannot be captured", "E290");
        self(self, capture, scope, deferred);
      }
      // A lambda has its own parameters and explicit captures, not the
      // enclosing function's hidden sequence or iteration aliases.
      self(self, node->tail, Scope{}, false);
      return;
    }
    if (node->kind == NodeKind::Block) {
      auto local = scope;
      for (const auto &statement : node->children) {
        self(self, statement, local, deferred);
        if (statement->kind == NodeKind::Binding) shadow(local, statement->names);
      }
      self(self, node->tail, local, deferred);
      return;
    }
    if (node->kind == NodeKind::ForIn) {
      auto local = scope;
      shadow(local, node->names);
      const auto *pack = lookup(node->children.front(), scope);
      if (pack && pack->whole) {
        if (types && !node->comptimeIteration)
          fail(node->span, "heterogeneous pack iteration requires comptime for", "E230");
        requireAvailable(node->children.front()->span, deferred);
        if (node->iterationBinding == IterationBinding::Exclusive && pack->mode == ParameterMode::In)
          fail(node->span, "writable iteration requires a writable value pack", "E230");
        if (node->comptimeIteration) {
          auto element = *pack;
          element.whole = false;
          local.emplace(node->names.front(), std::move(element));
        } else if (node->iterationBinding == IterationBinding::Value && pack->mode != ParameterMode::Value) {
          ActiveCopyTypes active;
          if (lacksGenericCopy(proveGenericCopy(program, file, pack->element, facts, active)))
            fail(node->span, "iterating a value pack by value requires a Copyable element", "E230");
        }
      } else {
        if (node->comptimeIteration) fail(node->span, "comptime for requires a value pack", "E230");
        self(self, node->children.front(), scope, deferred);
      }
      self(self, node->children[1], local, deferred);
      return;
    }
    if (node->kind == NodeKind::For) {
      auto local = scope;
      const auto &init = node->children.front();
      self(self, init, local, deferred);
      if (init && init->kind == NodeKind::Binding) shadow(local, init->names);
      for (const auto &part : llvm::drop_begin(node->children)) self(self, part, local, deferred);
      return;
    }
    if (node->kind == NodeKind::Arm) {
      auto local = scope;
      for (const auto &part : node->children) {
        self(self, part, scope, deferred);
        hidePattern(hidePattern, part, local);
      }
      shadow(local, node->names);
      self(self, node->tail, local, deferred);
      return;
    }
    if (node->kind == NodeKind::Binary && (node->text == "catch" || node->text == "orelse")) {
      self(self, node->children.front(), scope, deferred);
      auto local = scope;
      shadow(local, node->names);
      self(self, node->children.back(), local, deferred);
      return;
    }
    if (node->kind == NodeKind::Defer) {
      const auto &action = node->children.front();
      self(self, action, scope, deferred || action->kind == NodeKind::Block);
      return;
    }
    if (node->kind == NodeKind::Call || node->kind == NodeKind::New) {
      for (std::size_t i = 0; i < node->children.size(); ++i) {
        const auto &part = node->children[i];
        if (part && part->kind == NodeKind::PackExpansion && i + 1 == node->children.size())
          expansion(part, scope, deferred);
        else self(self, part, scope, deferred);
      }
      self(self, node->tail, scope, deferred);
      return;
    }
    for (const auto &part : node->children) self(self, part, scope, deferred);
    if (node->kind != NodeKind::Binding) self(self, node->tail, scope, deferred);
  };
  for (const auto &[name, value] : decl.initializers) {
    if (name == "self" && value && !value->children.empty() &&
        value->children.back()->kind == NodeKind::PackExpansion) {
      for (const auto &part : ArrayRef<Ast>(value->children).drop_back()) walk(walk, part, initial);
      expansion(value->children.back(), initial, false);
    } else walk(walk, value, initial);
  }
  walk(walk, decl.body, initial);
}

void auditGenericCopyDeclaration(Program &program, const File &file, const Decl &decl,
                                 GenericCopyFacts facts = {}, const Decl *owner = nullptr) {
  addGenericCopyFacts(facts, decl);
  if (decl.kind == DeclKind::Class || decl.kind == DeclKind::Enum ||
      decl.kind == DeclKind::Interface)
    owner = &decl;
  auto refreshSelf = [&](GenericCopyFacts &scope) {
    if (!owner || owner->generics.empty()) return;
    scope.erase("Self");
    ActiveCopyTypes active{owner};
    scope["Self"] = proveNominalCopy(program, file, *owner, scope, active);
  };
  if (owner == &decl) refreshSelf(facts);
  if (decl.kind == DeclKind::Conditional) {
    auditGenericCopyExpression(program, file, decl.body, facts);
    auto known = knownGenericCopyCondition(program, file, decl.body, facts);
    if (!known || *known) {
      auto yes = facts;
      refineGenericCopyFacts(program, file, decl.body, true, yes);
      refreshSelf(yes);
      for (const auto &member : decl.members)
        auditGenericCopyDeclaration(program, file, member, yes, owner);
    }
    if (!known || !*known) {
      auto no = facts;
      refineGenericCopyFacts(program, file, decl.body, false, no);
      refreshSelf(no);
      for (const auto &member : decl.otherwise)
        auditGenericCopyDeclaration(program, file, member, no, owner);
    }
    return;
  }
  if (decl.kind == DeclKind::Function) addValueParameterCopyFacts(program, file, decl, facts);
  auditValuePackUses(program, file, decl, facts);
  for (const auto &generic : decl.generics)
    for (auto bound = generic.type; bound; bound = bound->tail)
      if (bound->kind == NodeKind::TypeFunction)
        auditNestedGenericCopyTypes(program, file, bound, facts);
  for (const auto &parameter : decl.params)
    auditNestedGenericCopyTypes(program, file, parameter.type, facts);
  auditNestedGenericCopyTypes(program, file, decl.type, facts);
  for (const auto &attribute : decl.attributes)
    for (const auto &type : attribute.types)
      auditNestedGenericCopyTypes(program, file, type, facts);
  for (const auto &[name, value] : decl.initializers)
    auditGenericCopyExpression(program, file, value, facts);
  auditGenericCopyExpression(program, file, decl.body, facts);
  checkGenericBody(program, file, decl, facts, owner);
  if (program.options.auditGenericCopy && !facts.empty()) {
    GenericAuditBindings bindings;
    for (const auto &parameter : decl.params) {
      bindings.add(parameter.name, parameter.type);
      if (!parameter.comptime) bindings.visibleReceivers.insert(parameter.name);
    }
    for (const auto &[name, value] : decl.initializers) collectGenericAuditBindings(value, bindings);
    collectGenericAuditBindings(decl.body, bindings);
    for (const auto &[name, value] : decl.initializers)
      auditGenericCopyCalls(program, file, value, facts, bindings, owner != nullptr);
    auditGenericCopyCalls(program, file, decl.body, facts, bindings, owner != nullptr);
  }
  for (const auto &member : decl.members)
    auditGenericCopyDeclaration(program, file, member, facts, owner);
}

} // namespace

std::unique_ptr<Module> Program::build() {
  // Validate concrete unused signatures without emitting a function body.
  auto checkConcretePack = [&](Definition definition, Type *owner = nullptr) {
    auto expanded = specializePacks(definition, definition.decl->params.size() - 1);
    auto types = owner ? classTypes(owner) : Types{};
    auto values = owner ? owner->comptimeArguments : Constants{};
    auto signature = parameters(expanded, types, owner, values);
    const unsigned offset = owner && !expanded.decl->associated;
    for (unsigned i = 0; i < expanded.decl->params.size(); ++i)
      verifyValueParameter(signature[offset + i], parameterMode(expanded.decl->params[i].type),
                           expanded.decl->params[i].span);
  };
  std::size_t checked = 0;
  do {
    while (checked < files.size()) {
      indexFiles();
      const auto &file = files[checked++];
      if (file.standard && file.package == "net" && !hostedLinux64() && !hostedMac64())
        fail(file.span, "standard package 'net' requires hosted GNU/Linux or macOS on x86-64 or AArch64", "E290");
      for (const auto &decl : file.declarations) auditGenericCopyDeclaration(*this, file, decl);
      if (file.standard && file.package != root) continue;
      for (const auto &d : file.declarations) {
        std::set<std::string> seen;
        for (const auto &a : d.attributes) {
          if (!seen.insert(a.name).second) fail(a.span, "duplicate attribute '" + a.name + "'");
          if ((a.name == "borrowed" && a.value == "scoped" &&
               (d.kind == DeclKind::Class || d.kind == DeclKind::Enum)) ||
              (a.name == "repr" &&
               (d.kind == DeclKind::Enum || (d.kind == DeclKind::Class && a.value == "C"))) ||
              (d.kind == DeclKind::Class &&
               ((a.name == "copy" && (a.value == "enable" || a.value == "disabled")) ||
                (a.name == "move" && a.value == "disabled") || a.name == "implements" || a.name == "derive")))
            continue;
          fail(a.span, "invalid attribute '" + a.name + "' for declaration");
        }
        Definition def{&file, &d};
        if (d.name == "main") {
          if (d.external || d.exported) {
            if (!options.check && options.emit == "exe" && options.profile == "hosted")
              fail(d.span, "C symbol main conflicts with the generated host entry");
          } else {
            auto *result = type(d.type, file);
            if (result->kind == Kind::Result) result = result->parts[0];
            if (result != voidTy && result != integer(32, true))
              fail(d.span, "main must return void, !void, i32 or !i32");
            if (!file.explicitInput && !file.selected) continue;
          }
        }
        if (d.kind == DeclKind::Global) global(def);
        if ((d.kind == DeclKind::Enum || d.kind == DeclKind::Class) && d.generics.empty()) {
          auto *t = nominal(def, {});
          for (const auto *member : resolvedMembers(t))
            if (member->kind == DeclKind::Function && member->generics.empty() &&
                !hasComptimeParameters(*member)) {
              if (hasValuePack(*member)) checkConcretePack({&file, member}, t);
              else function({&file, member}, classTypes(t), t);
            }
        }
        if (d.kind == DeclKind::Function && d.generics.empty() && !hasComptimeParameters(d)) {
          if (hasValuePack(d)) checkConcretePack(def);
          else function(def);
        }
        if (d.kind == DeclKind::Alias && d.generics.empty()) named(d.name, file, d.span);
      }
      for (auto &[_, entry] : functions) lower(entry);
    }
    prepareGenericInterfaces();
    // A function pointer is fixed-size even when its parameter names an
    // enclosing record. Do not force that record's layout while resolving
    // its fields or an alias to the function pointer.
    while (!pendingValueParameters.empty()) {
      auto [parameter, span] = pendingValueParameters.front();
      pendingValueParameters.pop_front();
      verifyValueParameter(parameter, ParameterMode::Value, span);
    }
  } while (checked < files.size());
  emitGenericInterfaces();
  if (!deferredStackAlignment.empty())
    fail({}, "unresolved by-value generator frame layout", "E230");
  if (!options.check && options.emit == "exe" && options.profile == "hosted") {
    auto selected = std::ranges::find(files, true, &File::selected);
    if (selected == files.end()) fail({}, "no entry selected");
    auto def = resolve(*selected, "main", selected->span).at(0);
    if (module->getNamedValue("main")) fail(def.decl->span, "duplicate C entry symbol main");
    auto &entry = function(def);
    bool fallible = entry.result->kind == Kind::Result;
    bool returnsStatus = (fallible ? entry.result->parts[0] : entry.result) == integer(32, true);
    IRBuilder<> b(context);
    auto *main = Function::Create(FunctionType::get(b.getInt32Ty(), false), GlobalValue::ExternalLinkage,
                                  "main", *module);
    b.SetInsertPoint(BasicBlock::Create(context, "entry", main));
    auto *value = b.CreateCall(entry.ir);
    if (fallible) {
      auto *error = b.CreateExtractValue(value, 0);
      auto *ok = BasicBlock::Create(context, "ok", main);
      auto *bad = BasicBlock::Create(context, "error", main);
      b.CreateCondBr(b.CreateICmpEQ(error, b.getInt32(0)), ok, bad);
      b.SetInsertPoint(bad);
      auto *ptr = PointerType::getUnqual(context);
      Value *message = bytes("unknown error");
      for (const auto &[_, group] : definitions)
        for (auto def : group) {
          if (def.decl->kind != DeclKind::Error) continue;
          for (const auto &member : def.decl->members) {
            auto code = errorCode(def, member.name);
            message = b.CreateSelect(b.CreateICmpEQ(error, b.getInt32(code)),
                                     bytes(key(def) + "." + member.name), message);
          }
        }
      for (auto [code, label] : std::array{std::pair{0xfffffffeu, "NumericError.OutOfRange"},
                                           std::pair{0xfffffffdu, "IoError.WriteFailed"},
                                           std::pair{0xfffffffcu, "AllocationError.OutOfMemory"}})
        message = b.CreateSelect(b.CreateICmpEQ(error, b.getInt32(code)), bytes(label), message);
      auto report =
          module->getOrInsertFunction("fprintf", FunctionType::get(b.getInt32Ty(), {ptr, ptr}, true));
      b.CreateCall(report,
                   {standardStream(b, true), bytes("Vaqrin: unhandled error %s (%u)\n"), message, error});
      b.CreateRet(b.getInt32(1));
      b.SetInsertPoint(ok);
    }
    b.CreateRet(returnsStatus ? (fallible ? b.CreateExtractValue(value, 1) : value) : b.getInt32(0));
  }
  if (debug) debug->finalize();
  if (verifyModule(*module, &errs())) fail({}, "LLVM module verification failed", "E900");
  return std::move(module);
}

} // namespace vqr::detail

namespace vqr {

std::unique_ptr<llvm::Module> compile(llvm::LLVMContext &context, llvm::TargetMachine &target,
                                      const Options &options, Inputs &inputs) {
  return detail::Program(context, target, options, inputs).build();
}

} // namespace vqr
