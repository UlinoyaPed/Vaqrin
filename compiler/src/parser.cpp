#include "syntax.hpp"

#include <algorithm>
#include <initializer_list>
#include <iostream>
#include <optional>
#include <utility>

#include <llvm/Support/SaveAndRestore.h>

namespace vqr {
namespace {

Ast make(NodeKind kind, Span span, std::string text = {}, std::vector<Ast> children = {}) {
  auto node = std::make_shared<Node>();
  node->kind = kind;
  node->span = span;
  node->text = std::move(text);
  node->children = std::move(children);
  return node;
}

struct Operator {
  std::string_view text;
  int precedence;
};
constexpr int equalityPrecedence = 5;
constexpr int orderedPrecedence = 6;
constexpr int rangePrecedence = 7;
constexpr Operator operators[] = {{"catch", 1}, {"orelse", 2}, {"||", 3}, {"&&", 4},
                                  {"==", equalityPrecedence}, {"!=", equalityPrecedence},
                                  {"<", orderedPrecedence}, {"<=", orderedPrecedence},
                                  {">", orderedPrecedence}, {">=", orderedPrecedence},
                                  {"..", rangePrecedence}, {"..=", rangePrecedence},
                                  {"|", 8}, {"^", 9}, {"&", 10}, {"<<", 11}, {">>", 11}, {"<<%", 11},
                                  {"+", 12},    {"-", 12},  {"+%", 12},  {"-%", 12},
                                  {"*", 13},    {"/", 13},  {"%", 13},   {"*%", 13}};
// The EBNF permits overloads only for ordinary arithmetic and comparison.
constexpr std::string_view overloadOperators[] = {
    "+", "-", "*", "/", "%", "==", "!=", "<", "<=", ">", ">="};
constexpr std::string_view assignments[] = {
    "=",  "+=",  "-=",  "*=",   "/=",  "%=",  "<<=", ">>=",  "&=", "|=",
    "^=", "+%=",   "-%=", "*%=", "<<%=", "++", "--"};

class Parser {
public:
  explicit Parser(std::vector<Token> tokens, std::vector<FormatEvent> *events = nullptr)
      : tokens(std::move(tokens)), formatEvents(events) {}
  File file();

private:
  std::vector<Token> tokens;
  std::vector<FormatEvent> *formatEvents;
  void mark(FormatRole role) {
    if (formatEvents) formatEvents->push_back({role, current().span.begin});
  }
  std::size_t formatCheckpoint() const { return formatEvents ? formatEvents->size() : 0; }
  void restoreFormat(std::size_t checkpoint) {
    if (formatEvents) formatEvents->resize(checkpoint);
  }
  std::size_t pos = 0;
  unsigned split = 0, depth = 0;
  bool armExpression = false, patternOperand = false;

  struct Nest {
    Parser &p;
    explicit Nest(Parser &p) : p(p) {
      // Implementation stack budget, not a language type-depth limit.
      if (++p.depth > 256) {
        --p.depth;
        fail(p.current().span, "parser resource budget exceeded (syntax nesting)", "E110");
      }
    }
    ~Nest() { --p.depth; }
  };

  Token current(std::size_t ahead = 0) const {
    auto t = tokens.at(std::min(pos + ahead, tokens.size() - 1));
    if (split && !ahead) {
      t.text.erase(0, split);
      t.span.begin += split;
    }
    return t;
  }
  bool at(std::string_view text) const {
    auto t = current();
    return (t.kind == TokenKind::Punctuation || t.kind == TokenKind::Keyword) && t.text == text;
  }
  bool atWord(std::string_view text) const {
    auto t = current();
    return (t.kind == TokenKind::Name || t.kind == TokenKind::Keyword) && t.text == text;
  }
  bool eatWord(std::string_view text) {
    if (!atWord(text)) return false;
    take();
    return true;
  }
  Token take() {
    auto t = current();
    if (t.kind == TokenKind::End) fail(t.span, "unexpected end of file", "E110");
    ++pos;
    split = 0;
    return t;
  }
  bool eat(std::string_view text) {
    if (!at(text)) return false;
    take();
    return true;
  }
  Token require(std::string_view text) {
    if (!at(text)) fail(current().span, "expected '" + std::string(text) + "'", "E110");
    return take();
  }
  Token name(bool ignore = false) {
    if (current().kind != TokenKind::Name && !(ignore && at("_")))
      fail(current().span, "expected an identifier", "E110");
    return take();
  }
  bool typePunctuation(char c) {
    auto t = current();
    if (t.kind != TokenKind::Punctuation || t.text.empty() || t.text[0] != c) return false;
    if (t.text.size() == 1)
      take();
    else
      ++split;
    return true;
  }

  template <class Read> void list(std::string_view end, Read read) {
    if (!at(end)) {
      do {
        if (at(end)) break;
        read();
      } while (eat(","));
    }
    require(end);
  }
  bool closesGeneric() const {
    auto t = current();
    return t.kind == TokenKind::Punctuation && t.text.starts_with(">");
  }
  void endGeneric() {
    if (!typePunctuation('>')) fail(current().span, "expected '>'", "E110");
  }
  std::vector<Ast> args(std::string_view end) {
    std::vector<Ast> items;
    list(end, [&] {
      auto start = current().span;
      Ast item;
      if (end == ")" && (at("in") || atWord("mut"))) {
        auto mode = take();
        item = make(NodeKind::Argument, mode.span, mode.text, {expression()});
      } else {
        item = expression();
        if (end == ")") item->argumentStart = start;
      }
      if (end == ")" && eat("...")) {
        auto target = argumentExpression(item);
        if (target->kind == NodeKind::Move) target = target->children.front();
        if (target->kind != NodeKind::Name)
          fail(start, "pack expansion requires a value pack identifier", "E110");
        if (!at(end) && !(at(",") && current(1).text == end))
          fail(start, "value pack expansion must be the final argument", "E110");
        item = make(NodeKind::PackExpansion, start, "", {item});
      }
      items.push_back(std::move(item));
    });
    return items;
  }

  std::vector<Attribute> attributes(bool classHeader = false);
  Decl declaration(bool member = false, bool iface = false);
  void members(std::vector<Decl> &out, bool iface);
  void parameters(Decl &d);
  void genericParameters(Decl &d);
  Ast type(bool inferArray = false, bool callableConstraint = false);
  Ast parameterType();
  std::vector<Ast> genericArguments();
  Ast block();
  Ast fields(Ast target = {});
  Ast statement(bool header = false);
  Ast expression(int minimum = 1, bool excludeFields = false);
  Ast primary(bool excludeFields);
  Ast interpolation(Token literal);
  Ast lambda(bool excludeFields);
  Ast postfix(Ast base, bool excludeFields);
  Ast loop();
  Ast match();
  Ast selection();
  Ast pattern();
  bool bindingAhead(bool iteration = false) const;
};

File Parser::file() {
  File f;
  f.span = current().span;
  if (eat("package")) {
    f.package = name().text;
    eat(";");
  }
  while (at("import")) {
    mark(f.imports.empty() ? FormatRole::Blank : FormatRole::Line);
    take();
    require("(");
    if (at(")")) fail(current().span, "import requires at least one item", "E110");
    list(")", [&] {
      Import item;
      item.span = current().span;
      if (current().kind == TokenKind::Text)
        fail(item.span, "file imports are not supported; use a logical package import", "E110");
      item.path = item.alias = name().text;
      while (eat("/")) {
        item.alias = name().text;
        item.path += '/' + item.alias;
      }
      if (eat("as")) item.alias = name().text;
      f.imports.push_back(std::move(item));
    });
    eat(";");
  }
  while (current().kind != TokenKind::End) {
    mark(FormatRole::Blank);
    f.declarations.push_back(declaration());
  }
  for (const auto &token : tokens) {
    if (!token.interpolation) continue;
    f.imports.push_back({false, "std/fmt", " <format>", token.span});
    break;
  }
  return f;
}

std::vector<Attribute> Parser::attributes(bool classHeader) {
  std::vector<Attribute> out;
  // A serialized name belongs to a field, even at the start of the class
  // body immediately after the class-level attributes.
  while (at("#") && !(classHeader && current(1).text == "serde_name")) {
    mark(FormatRole::Line);
    take();
    auto t = at("move") ? take() : name();
    if (t.text == "return_borrow")
      fail(t.span, "#return_borrow has been removed; return an ordinary pointer or view", "E110");
    require(":");
    if (t.text == "implements") {
      Attribute attribute{t.text, t.span, ""};
      do {
        attribute.types.push_back(type());
      } while (eat(","));
      eat(";");
      out.push_back(std::move(attribute));
      continue;
    }
    if (t.text == "serde_name") {
      auto value = take();
      if (value.kind != TokenKind::Text) fail(value.span, "expected a serialized field name", "E110");
      eat(";");
      out.push_back({t.text, t.span, std::move(value.text)});
      continue;
    }
    std::string value;
    while (current().kind != TokenKind::End && !current().newline && !at(";") && !at("}"))
      value += take().text;
    if (value.empty()) fail(t.span, "attribute requires a value", "E110");
    eat(";");
    out.push_back({t.text, t.span, value});
  }
  if (!out.empty()) mark(FormatRole::Line);
  return out;
}

void Parser::parameters(Decl &d) {
  require("(");
  list(")", [&] {
    auto start = d.params.size();
    bool comptime = eat("comptime");
    do {
      auto t = name(true);
      d.params.push_back({t.text, t.span, nullptr, comptime});
    } while (!at(":") && eat(","));
    require(":");
    auto t = parameterType();
    const bool pack = eat("...");
    if (pack) {
      if (d.params.size() != start + 1 || d.params.back().name == "_" || comptime)
        fail(d.params.back().span, "value pack requires one named runtime parameter", "E110");
      if (!at(")") && !(at(",") && current(1).text == ")"))
        fail(d.params.back().span, "value pack must be the final parameter", "E110");
      for (std::size_t i = 0; i < start; ++i)
        if (d.params[i].name == d.params.back().name)
          fail(d.params.back().span, "duplicate value pack name", "E110");
    }
    for (; start < d.params.size(); ++start) {
      d.params[start].type = t;
      d.params[start].pack = pack;
    }
  });
}

void Parser::genericParameters(Decl &d) {
  if (!eat("<")) return;
  if (closesGeneric()) fail(current().span, "generic parameter list requires at least one parameter", "E110");
  do {
    if (closesGeneric()) break;
    bool c = eat("comptime");
    auto t = name();
    const bool pack = eat("...");
    if (pack && (c || d.kind != DeclKind::Function))
      fail(t.span, "a type pack requires a native generic function or method", "E110");
    Ast constraint;
    if (eat(":")) {
      auto constraintItem = [&]() {
        auto prefix = current();
        const bool unsafeMove = at("unsafe") && current(1).text == "move";
        if (unsafeMove) take();
        if (atWord("mut") && current(1).text == "func")
          fail(prefix.span, "write 'func#' for a writable callable constraint", "E110");
        if (at("move")) {
          take();
          if (!at("func"))
            fail(current().span, "a callable receiver mode must be followed by 'func'", "E110");
          auto item = type(false, true);
          if (item->callableReceiver == ParameterMode::Mut)
            fail(prefix.span, "a consuming callable constraint cannot use '#'", "E110");
          item->span.begin = prefix.span.begin;
          item->callableReceiver = ParameterMode::Move;
          if (unsafeMove) item->text = "unsafe";
          return item;
        }
        return type(false, true);
      };
      constraint = c ? type() : constraintItem();
      if (!c) {
        auto current = constraint;
        while (eat("+")) {
          current->tail = constraintItem();
          current = current->tail;
        }
        if (at("&")) fail(this->current().span, "use '+' to combine trait constraints", "E110");
      }
    }
    if (c && !constraint) fail(t.span, "comptime parameter requires a type", "E110");
    if (pack && !closesGeneric() && !(at(",") && current(1).text.starts_with(">")))
      fail(t.span, "type pack must be the final generic parameter", "E110");
    d.generics.push_back({t.text, t.span, constraint, c, pack});
  } while (eat(","));
  endGeneric();
}

// Propagate suspension permission only through statement control flow. A
// block evaluated as an operand cannot suspend a partially evaluated expression.
void checkYieldContext(const Ast &node, bool generator, bool statement) {
  if (!node) return;
  const auto kind = node->kind;
  if (kind == NodeKind::Yield && (!generator || !statement))
    fail(node->span, generator ? "yield cannot suspend inside an expression"
                               : "yield is only allowed in a generator body, outside deferred cleanup and nested functions",
         "E231");
  if (generator && kind == NodeKind::Return && !node->children.empty())
    fail(node->span, "generator return cannot have a value; use 'yield (a, b); return;' to yield a final tuple", "E231");
  const bool ownBody = generator && kind != NodeKind::Lambda && kind != NodeKind::Defer;
  for (std::size_t i = 0; i < node->children.size(); ++i) {
    bool nestedStatement = statement &&
        (kind == NodeKind::Block || (kind == NodeKind::If && i > 0) ||
         (kind == NodeKind::Switch && i > 0) || kind == NodeKind::Unsafe ||
         ((kind == NodeKind::For || kind == NodeKind::ForIn) && i + 1 == node->children.size()));
    checkYieldContext(node->children[i], ownBody, nestedStatement);
  }
  checkYieldContext(node->tail, ownBody, statement && (kind == NodeKind::Block || kind == NodeKind::Arm));
}

Decl Parser::declaration(bool member, bool iface) {
  Nest nesting(*this);
  Decl d{};
  d.span = current().span;
  d.attributes = attributes();
  d.visible = eat("pub") || iface;
  d.comptime = eat("comptime");
  d.unsafe = eat("unsafe");
  d.external = eat("extern");
  d.exported = !d.external && eat("export");
  if (d.external || d.exported) {
    auto abi = take();
    if (abi.kind != TokenKind::Text || abi.text != "C") fail(abi.span, "expected C ABI", "E110");
  }
  d.associated = member && eat("static");
  if (d.comptime && at("var"))
    fail(current().span, "compile-time bindings require 'comptime const', not 'comptime var'", "E110");
  bool isConst = eat("const");
  if (atWord("async") && current(1).text == "generator")
    fail(current().span, "async generators are not supported", "E110");
  bool isOperator = member && eat("operator");
  d.generator = !isOperator && eat("generator");
  if (d.generator && (member || d.comptime || d.external || d.exported || isConst))
    fail(d.span, "generators must be native runtime functions declared at package scope", "E110");
  if (member && !d.associated && at("move") && current(1).text == "method") {
    take();
    d.consumingReceiver = true;
  }
  const bool instanceMethod = member && !d.associated && eatWord("method");
  const bool specialMember = member && !iface && !d.associated &&
      (atWord("init") || atWord("deinit") || atWord("copy") || atWord("clone"));
  if (isOperator || d.generator || instanceMethod || specialMember || eat("func")) {
    d.kind = DeclKind::Function;
    const bool markedReceiver = !isOperator && !d.generator && !specialMember && eat("#");
    auto n = (isOperator || at("select") || (d.associated && at("new"))) ? take() : name();
    if (isOperator && (n.kind != TokenKind::Punctuation ||
                       std::ranges::find(overloadOperators, n.text) == std::end(overloadOperators)))
      fail(n.span, "operator is not overloadable", "E110");
    if (isOperator && d.associated)
      fail(n.span, "a binary operator requires an instance receiver", "E110");
    d.name = isOperator ? "operator" + n.text : n.text;
    const bool lifecycle = d.name == "init" || d.name == "deinit";
    if (isConst)
      fail(d.span, "'const func' was removed; instance methods are read-only by default", "E110");
    if (member && !d.associated && !isOperator && !instanceMethod && !specialMember)
      fail(n.span, "instance declarations use 'method' or an independent special member such as 'init'", "E110");
    if (markedReceiver && !instanceMethod)
      fail(n.span, "'#' requires a writable instance method declaration", "E110");
    if (instanceMethod && (lifecycle || d.name == "copy" || d.name == "clone"))
      fail(n.span, "special members are declared without 'method'", "E110");
    if (specialMember && (d.external || d.exported || d.comptime || (d.unsafe && d.name != "clone")))
      fail(n.span, "invalid modifier on special member", "E110");
    if (d.consumingReceiver && (markedReceiver || d.external || d.exported || d.comptime))
      fail(n.span, "a consuming method requires an unmarked native runtime receiver", "E110");
    d.readOnly = member && !d.associated && !lifecycle && !markedReceiver && !d.consumingReceiver;
    if (!isOperator) d.nameSpan = n.span;
    if (d.generator && d.name == "main") fail(n.span, "main cannot be a generator", "E110");
    if (!specialMember || d.name == "init") genericParameters(d);
    parameters(d);
    if (isOperator) {
      if (d.params.size() != 1)
        fail(n.span, "binary operator requires exactly one argument", "E110");
      const auto &right = d.params.front().type;
      const auto mode = parameterMode(right);
      if (mode != ParameterMode::Value && mode != ParameterMode::In)
        fail(right->span, "operator argument must be by value or read-only in", "E110");
    }
    if (hasTypePack(d) && (specialMember || iface || d.external || d.exported ||
                           d.comptime || d.generator || isOperator))
      fail(d.generics.back().span, "type packs require a native statically specialized function or method", "E110");
    if (hasTypePack(d) && hasValuePack(d)) {
      const auto &types = d.generics.back();
      auto element = d.params.back().type;
      if (parameterMode(element) != ParameterMode::Value) element = element->children.front();
      if (element->kind != NodeKind::TypeName || element->text != types.name || !element->children.empty())
        fail(element->span, "heterogeneous value pack must use the declared type pack", "E230");
    }
    if (hasValuePack(d) && (iface || d.external || d.exported || d.comptime || d.generator || isOperator))
      fail(d.params.back().span, "value packs require a native statically specialized runtime declaration", "E110");
    if (specialMember && d.name != "init" && !d.params.empty())
      fail(d.params.front().span, "special member takes no parameters", "E110");
    if (d.generator)
      for (const auto &param : d.params)
        if (parameterMode(param.type) == ParameterMode::In || parameterMode(param.type) == ParameterMode::Mut)
          fail(param.span, "a generator cannot retain an in or mut parameter", "E230");
    if (!(specialMember && (d.name == "deinit" || (d.name == "init" && (at(":") || at("{")))))) {
      mark(FormatRole::SpaceBefore);
      d.type = type();
    } else
      d.type = make(NodeKind::TypeName, n.span, "void");
    if (atWord("from"))
      fail(current().span, "'from' return source clauses have been removed; return an ordinary pointer or view", "E110");
    if (at(":")) {
      if (!specialMember || d.name != "init")
        fail(current().span, "constructor initializers require an independent init declaration", "E110");
      mark(FormatRole::SpaceBefore);
      take();
      do {
        auto field = at("self") ? take() : name();
        require("(");
        auto values = args(")");
        d.initializers.emplace_back(field.text, make(NodeKind::Tuple, field.span, "", std::move(values)));
      } while (eat(","));
    }
    if (iface || d.external)
      require(";");
    else {
      d.body = block();
      checkYieldContext(d.body, d.generator, true);
      eat(";");
    }
    return d;
  }
  if (isConst || eat("var") || (member && (d.embed = eat("embed")))) {
    d.kind = member ? DeclKind::Field : DeclKind::Global;
    d.readOnly = isConst;
    if (d.embed && !(current().kind == TokenKind::Name && current(1).text == ":")) {
      d.type = type();
      auto dot = d.type->text.rfind('.');
      d.name = d.type->text.substr(dot == std::string::npos ? 0 : dot + 1);
    } else {
      auto id = name();
      d.name = id.text;
      d.nameSpan = id.span;
      if (eat(":")) d.type = type();
    }
    if (eat("=")) d.body = expression();
    if (!d.type && !d.body) fail(d.span, "binding requires a type or initializer", "E110");
    require(";");
    return d;
  }
  if (member) fail(current().span, "expected class or interface member", "E110");
  if (eat("type")) {
    d.kind = DeclKind::Alias;
    auto id = name();
    d.name = id.text;
    d.nameSpan = id.span;
    genericParameters(d);
    require("=");
    d.type = type();
    require(";");
    return d;
  }
  if (eat("error"))
    d.kind = DeclKind::Error;
  else if (eat("enum"))
    d.kind = DeclKind::Enum;
  else if (eat("class"))
    d.kind = DeclKind::Class;
  else if (eat("interface"))
    d.kind = DeclKind::Interface;
  else
    fail(current().span, "expected a declaration", "E110");
  auto id = name();
  d.name = id.text;
  d.nameSpan = id.span;
  genericParameters(d);
  mark(FormatRole::Block);
  require("{");
  auto inside = attributes(d.kind == DeclKind::Class);
  d.attributes.insert(d.attributes.end(), inside.begin(), inside.end());
  if (d.kind == DeclKind::Enum || d.kind == DeclKind::Error) {
    list("}", [&] {
      mark(FormatRole::Line);
      auto v = name();
      Decl m{};
      m.kind = DeclKind::Variant;
      m.span = v.span;
      m.name = v.text;
      if (d.kind == DeclKind::Enum && eat("("))
        list(")", [&] { m.params.push_back({"", current().span, type(), false}); });
      if (d.kind == DeclKind::Enum && eat("=")) m.body = expression();
      d.members.push_back(std::move(m));
    });
  } else {
    members(d.members, d.kind == DeclKind::Interface);
  }
  eat(";");
  return d;
}

void Parser::members(std::vector<Decl> &out, bool iface) {
  Nest nesting(*this);
  while (!eat("}")) {
    mark(FormatRole::Line);
    if (at("public") || at("private"))
      fail(current().span, "use 'pub' on each public member; class members are private by default", "E110");
    if (!iface && at("comptime") && current(1).kind == TokenKind::Keyword && current(1).text == "if") {
      Decl conditional{};
      conditional.kind = DeclKind::Conditional;
      conditional.span = take().span;
      require("if");
      conditional.body = expression(1, true);
      mark(FormatRole::Block);
      require("{");
      members(conditional.members, false);
      if (eat("else")) {
        mark(FormatRole::Block);
        require("{");
        members(conditional.otherwise, false);
      }
      out.push_back(std::move(conditional));
      continue;
    }
    auto member = declaration(true, iface);
    if (iface && (member.kind != DeclKind::Function || member.external || member.exported || member.associated))
      fail(member.span, "an interface member must be an instance method", "E110");
    out.push_back(std::move(member));
  }
}

std::vector<Ast> Parser::genericArguments() {
  require("<");
  if (closesGeneric()) fail(current().span, "generic argument list requires at least one argument", "E110");
  std::vector<Ast> items;
  do {
    if (closesGeneric()) break;
    if (current().kind == TokenKind::Number || current().kind == TokenKind::Character ||
        at("-") || at("true") || at("false"))
      items.push_back(expression(14));
    else if (at("(")) {
      auto oldPos = pos;
      auto oldSplit = split;
      auto oldFormat = formatCheckpoint();
      try {
        items.push_back(type());
      } catch (const Diagnostic &) {
        pos = oldPos;
        split = oldSplit;
        restoreFormat(oldFormat);
        require("(");
        items.push_back(expression());
        require(")");
      }
    } else
      items.push_back(type());
    if (eat("...")) {
      const auto &arg = items.back();
      if (arg->kind != NodeKind::TypeName || !arg->children.empty())
        fail(arg->span, "type expansion requires a type pack identifier", "E110");
      if (!closesGeneric() && !(at(",") && current(1).text.starts_with(">")))
        fail(arg->span, "type pack expansion must be the final type argument", "E110");
      items.back() = make(NodeKind::PackExpansion, arg->span, "type", {arg});
    }
  } while (eat(","));
  endGeneric();
  return items;
}

Ast Parser::parameterType() {
  auto start = current();
  if (!eat("in") && !eatWord("mut") && !eat("move") && !eat("owned")) return type();
  if (current().kind == TokenKind::Punctuation && current().text.starts_with('&'))
    fail(current().span, "write the data type directly after the parameter mode", "E110");
  auto data = type();
  return make(NodeKind::TypePrefix, start.span, start.text, {data});
}

Ast Parser::type(bool inferArray, bool callableConstraint) {
  Nest nesting(*this);
  auto start = current();
  if (at("in") || atWord("mut") || at("move") || at("owned"))
    fail(start.span, "parameter mode is only permitted in parameter lists", "E110");
  if (eatWord("ref")) {
    if (at("#") || atWord("mut"))
      fail(start.span, "writable reference types have been removed; use a pointer type or a fixed ref# binding",
           "E110");
    fail(start.span, "reference types have been removed; use a pointer type or a fixed ref binding", "E110");
  }
  if (start.kind == TokenKind::Punctuation && start.text.starts_with('&'))
    fail(start.span, "legacy reference type; use a fixed 'ref name = place' binding or a pointer type", "E110");
  if (typePunctuation('?') || eat("!") || eat("^") || eat("*") || eat("const")) {
    auto key = start.text;
    if (key == "*" && eat("const")) {
      key = "*const";
      mark(FormatRole::SpaceBefore);
    }
    auto inner = type();
    return make(NodeKind::TypePrefix, start.span, key, {inner});
  }
  if (eat("[")) {
    if (eat("]")) {
      mark(FormatRole::TightBefore);
      auto key = eat("const") ? "[]const" : "[]";
      if (std::string_view(key) == "[]const") mark(FormatRole::SpaceBefore);
      return make(NodeKind::TypePrefix, start.span, key, {type()});
    }
    Ast count;
    if (eat("_")) {
      if (!inferArray) fail(start.span, "inferred array length requires an array constructor", "E111");
    } else
      count = expression();
    require("]");
    mark(FormatRole::TightBefore);
    return make(NodeKind::TypeArray, start.span, "", {count, type()});
  }
  if (eat("(")) {
    if (at(")")) fail(start.span, "empty tuple type", "E110");
    auto first = type();
    if (eat(")")) return first;
    require(",");
    std::vector<Ast> parts{first};
    list(")", [&] { parts.push_back(type()); });
    return make(NodeKind::TypeTuple, start.span, "", std::move(parts));
  }
  const bool unsafeCallable = eat("unsafe");
  bool c = eat("extern");
  if (c) {
    auto abi = take();
    if (abi.kind != TokenKind::Text || abi.text != "C") fail(abi.span, "expected C ABI", "E110");
  }
  if (c || unsafeCallable || at("func")) {
    require("func");
    const bool markedReceiver = eat("#");
    if (markedReceiver && !callableConstraint)
      fail(start.span, "'func#' is only a function type in callable constraints", "E110");
    require("(");
    std::vector<Ast> types;
    std::vector<Parameter> parameters;
    list(")", [&] {
      Parameter parameter{};
      if (current().kind == TokenKind::Name && current(1).text == ":") {
        auto label = take();
        parameter.name = label.text;
        parameter.span = label.span;
        require(":");
        if (std::ranges::find(parameters, parameter.name, &Parameter::name) != parameters.end())
          fail(label.span, "duplicate function type parameter", "E110");
      }
      parameters.push_back(std::move(parameter));
      types.push_back(parameterType());
    });
    auto n = make(NodeKind::TypeFunction, start.span,
                  unsafeCallable ? (c ? "unsafe C" : "unsafe") : (c ? "C" : ""), std::move(types));
    if (markedReceiver) n->callableReceiver = ParameterMode::Mut;
    if (atWord("borrow") && current(1).text == "(")
      fail(current().span, "borrow(...) has been removed; return an ordinary pointer or view", "E110");
    mark(FormatRole::SpaceBefore);
    n->type = type();
    if (atWord("from"))
      fail(current().span, "'from' return source clauses have been removed; return an ordinary pointer or view", "E110");
    n->parameters = std::move(parameters);
    return n;
  }
  auto id = name();
  auto leaf = id.span;
  while (eat(".")) {
    auto member = name();
    leaf = member.span;
    id.text += '.' + member.text;
  }
  std::vector<Ast> types;
  if (at("<")) types = genericArguments();
  auto result = make(NodeKind::TypeName, id.span, id.text, std::move(types));
  result->bindingSpans.push_back(leaf);
  return result;
}

bool Parser::bindingAhead(bool iteration) const {
  std::size_t i = 0;
  do {
    bool reference = current(i).text == "&";
    if (reference) ++i;
    auto t = current(i++);
    if (reference && t.kind != TokenKind::Name) return false;
    if (t.kind != TokenKind::Name && t.text != "_") return false;
  } while (current(i).text == "," && ++i);
  return current(i).text == (iteration ? "in" : ":=");
}

Ast Parser::statement(bool header) {
  if (atWord("ref") && (current(2).text == "=" ||
                    (current(1).text == "#" && current(3).text == "="))) {
    auto start = take();
    bool writable = eat("#");
    auto binding = name();
    require("=");
    auto n = make(NodeKind::Binding, start.span, writable ? "ref#" : "ref", {expression(1, header)});
    n->names.push_back(binding.text);
    n->bindingSpans.push_back(binding.span);
    return n;
  }
  if (at("comptime") && current(1).text == "for") {
    auto start = take();
    auto node = loop();
    if (node->kind != NodeKind::ForIn || node->names.size() != 1 || node->names.front() == "_" ||
        node->iterationBinding != IterationBinding::Value || node->children[0]->kind != NodeKind::Name)
      fail(start.span, "comptime for requires a named element and value pack identifier", "E110");
    node->comptimeIteration = true;
    return node;
  }
  if (at("var") || at("const") || at("comptime")) {
    auto t = take();
    if (t.text == "comptime") require("const");
    auto n = make(NodeKind::Binding, t.span, t.text);
    if (t.text == "var" && at("&"))
      fail(current().span, "legacy reference binding; use 'ref name = place' or 'ref# name = place'", "E110");
    if (t.text != "comptime" && at("(")) {
      n->tail = pattern();
      if (n->tail->kind != NodeKind::PatternTuple)
        fail(n->tail->span, "expected an irrefutable tuple binding pattern", "E110");
      auto collect = [&](auto &&self, const Ast &item) -> void {
        if (item->kind == NodeKind::PatternTuple) {
          for (const auto &child : item->children) self(self, child);
        } else if (item->kind == NodeKind::PatternName || item->kind == NodeKind::PatternAny) {
          n->names.push_back(item->kind == NodeKind::PatternAny ? "_" : item->text);
          n->bindingSpans.push_back(item->span);
        } else {
          fail(item->span, "local tuple declaration requires an irrefutable tuple binding pattern", "E110");
        }
      };
      collect(collect, n->tail);
      require("=");
      n->children.push_back(expression());
      return n;
    }
    auto binding = name(t.text == "var");
    n->names.push_back(binding.text);
    n->bindingSpans.push_back(binding.span);
    if (t.text == "var" && at(",")) {
      if (binding.text == "_") fail(binding.span, "multiple declarations require named bindings", "E110");
      while (eat(",")) {
        auto item = name();
        n->names.push_back(item.text);
        n->bindingSpans.push_back(item.span);
      }
      require(":");
      n->type = type();
      if (at("=")) fail(current().span, "multiple variable declarations cannot have an initializer", "E110");
      return n;
    }
    if (eat(":")) n->type = type();
    if (eat("=")) n->children.push_back(expression());
    if (!n->type && n->children.empty()) fail(t.span, "binding requires a type or initializer", "E110");
    if (n->children.empty() && t.text != "var") fail(t.span, "constant requires an initializer", "E110");
    return n;
  }
  if (bindingAhead()) {
    auto n = make(NodeKind::Binding, current().span, ":=");
    do {
      if (at("&"))
        fail(current().span, "legacy reference binding; use 'ref name = place' or 'ref# name = place'", "E110");
      auto binding = name(true);
      n->names.push_back(binding.text);
      n->bindingSpans.push_back(binding.span);
    } while (eat(","));
    require(":=");
    n->children.push_back(expression());
    return n;
  }
  auto left = expression(1, header);
  auto s = current();
  if (s.kind == TokenKind::Punctuation && std::ranges::find(assignments, s.text) != std::end(assignments)) {
    take();
    std::vector<Ast> items{left};
    if (s.text != "++" && s.text != "--") items.push_back(expression(1, header));
    return make(NodeKind::Assign, s.span, s.text, std::move(items));
  }
  return left;
}

Ast Parser::fields(Ast target) {
  Nest nesting(*this);
  auto opening = require("{");
  auto n = make(NodeKind::Fields, opening.span);
  if (target) n->children.push_back(std::move(target));
  list("}", [&] {
    auto field = name();
    n->names.push_back(field.text);
    n->bindingSpans.push_back(field.span);
    require(":");
    n->children.push_back(expression());
  });
  return n;
}

Ast Parser::block() {
  Nest nesting(*this);
  mark(FormatRole::Block);
  auto t = require("{");
  auto block = make(NodeKind::Block, t.span);
  auto previous = std::exchange(armExpression, false);
  while (!eat("}")) {
    mark(FormatRole::Line);
    Ast n;
    if (at("drop")) {
      auto start = take();
      if (current().kind != TokenKind::Name)
        fail(current().span, "drop requires a named local binding", "E110");
      auto target = name();
      if (!eat(";"))
        fail(current().span, "drop requires a complete binding followed by ';'", "E110");
      auto action = make(NodeKind::Drop, start.span, target.text);
      action->bindingSpans.push_back(target.span);
      block->children.push_back(action);
      continue;
    }
    if (at("yield")) {
      auto start = take();
      if (atWord("from")) fail(current().span, "yield from is not supported", "E110");
      auto item = expression();
      if (at(",")) fail(current().span, "yield a tuple using parentheses", "E110");
      require(";");
      block->children.push_back(make(NodeKind::Yield, start.span, "", {item}));
      continue;
    }
    if (at("defer")) {
      auto start = take();
      auto action = at("{") ? this->block() : expression();
      if (action->kind != NodeKind::Block && action->kind != NodeKind::Call)
        fail(action->span, "defer requires a call or a block", "E110");
      n = make(NodeKind::Defer, start.span, "", {action});
    } else
      n = statement();
    bool semicolon = eat(";");
    if (n->kind == NodeKind::Defer) {
      if (!semicolon && n->children.front()->kind != NodeKind::Block)
        fail(current().span, "expected ';' after deferred call", "E110");
    } else if (n->kind == NodeKind::Binding || n->kind == NodeKind::Assign || n->kind == NodeKind::Return ||
               n->kind == NodeKind::Break || n->kind == NodeKind::Continue) {
      if (!semicolon && !at("}")) fail(current().span, "expected ';' after statement", "E110");
      if (!semicolon && n->kind != NodeKind::Break && n->kind != NodeKind::Continue &&
          n->kind != NodeKind::Return)
        fail(current().span, "expected ';' after statement", "E110");
    } else if (!semicolon && at("}") && n->kind != NodeKind::For && n->kind != NodeKind::ForIn) {
      block->tail = n;
      require("}");
      break;
    } else if (!semicolon && n->kind != NodeKind::Block && n->kind != NodeKind::If &&
               n->kind != NodeKind::Switch && n->kind != NodeKind::Unsafe && n->kind != NodeKind::For &&
               n->kind != NodeKind::ForIn) {
      fail(current().span, "expected ';' after expression", "E110");
    }
    block->children.push_back(n);
  }
  armExpression = previous;
  return block;
}

Ast Parser::loop() {
  auto t = require("for");
  if (at("{")) return make(NodeKind::For, t.span, "", {nullptr, nullptr, nullptr, block()});
  const bool explicitRef = atWord("ref");
  const bool shared = explicitRef && current(1).kind == TokenKind::Name && current(2).text == "in";
  const bool exclusive = explicitRef && current(1).text == "#" &&
                         current(2).kind == TokenKind::Name && current(3).text == "in";
  if (shared || exclusive || bindingAhead(true)) {
    auto n = make(NodeKind::ForIn, t.span);
    if (shared || exclusive) {
      take(); // contextual ref
      if (exclusive) require("#");
      auto binding = name();
      n->names.push_back(binding.text);
      n->bindingSpans.push_back(binding.span);
      n->iterationBinding = exclusive ? IterationBinding::Exclusive : IterationBinding::Shared;
    } else {
      do {
        if (at("&"))
          fail(current().span, "legacy '&' iteration binding; use 'for ref', 'for ref#', or an explicit dereference", "E110");
        auto binding = name(true);
        n->names.push_back(binding.text);
        n->bindingSpans.push_back(binding.span);
      } while (eat(","));
    }
    require("in");
    n->children.push_back(expression(1, true));
    n->children.push_back(block());
    return n;
  }
  // 'let' is reserved: commit to a pattern loop without falling back.
  if (at("let")) {
    auto let = take();
    auto matched = pattern();
    require("=");
    auto source = expression(1, true);
    auto arm = make(NodeKind::Arm, matched->span, "", {matched});
    arm->tail = block();
    auto attempt = make(NodeKind::Switch, let.span, "", {source, arm});
    // Only the implicit unmatched path exits.
    attempt->tail = make(NodeKind::Break, let.span);
    auto iteration = make(NodeKind::Block, arm->tail->span, "", {attempt});
    return make(NodeKind::For, t.span, "", {nullptr, nullptr, nullptr, iteration});
  }
  Ast first, condition, step;
  if (!at(";")) first = statement(true);
  if (first && at("{")) {
    // The first clause was parsed once with the body brace excluded from
    // postfix construction. Without a separator it must be a condition.
    if (first->kind == NodeKind::Binding || first->kind == NodeKind::Assign)
      fail(current().span, "expected ';' after for initializer", "E110");
    return make(NodeKind::For, t.span, "", {nullptr, first, nullptr, block()});
  }
  require(";");
  if (!at(";")) condition = expression();
  require(";");
  if (!at("{")) step = statement(true);
  return make(NodeKind::For, t.span, "", {first, condition, step, block()});
}

Ast Parser::pattern() {
  Nest nesting(*this);
  auto t = current();
  auto valuePattern = [&] {
    llvm::SaveAndRestore context(patternOperand, true);
    return make(NodeKind::PatternValue, t.span, "", {expression(rangePrecedence, true)});
  };
  if (eat("=")) return valuePattern();
  if (eat("_")) return make(NodeKind::PatternAny, t.span);
  if (at("&"))
    fail(t.span, "legacy indirect pattern; bind the payload, then explicitly dereference a Box or pointer", "E110");
  if (atWord("ref") && (current(1).kind == TokenKind::Name || current(1).text == "#")) {
    take();
    const bool writable = eat("#");
    auto binding = name();
    return make(writable ? NodeKind::PatternMutRef : NodeKind::PatternRef, binding.span, binding.text);
  }
  if (eat("null")) return make(NodeKind::PatternCase, t.span, "null");
  if (eat("(")) {
    if (at(")")) fail(current().span, "empty tuple pattern", "E110");
    auto first = pattern();
    if (eat(")")) return first;
    require(",");
    auto p = make(NodeKind::PatternTuple, t.span, "", {first});
    list(")", [&] { p->children.push_back(pattern()); });
    return p;
  }
  if (t.kind == TokenKind::Name) {
    take();
    auto key = t.text;
    while (eat("."))
      key += '.' + name().text;
    if (!at("(") && key == t.text) return make(NodeKind::PatternName, t.span, key);
    auto p = make(NodeKind::PatternCase, t.span, key);
    if (eat("(")) list(")", [&] { p->children.push_back(pattern()); });
    return p;
  }
  return valuePattern();
}

Ast Parser::match() {
  auto t = require("switch");
  auto n = make(NodeKind::Switch, t.span, "", {expression(1, true)});
  mark(FormatRole::Block);
  require("{");
  while (!eat("}")) {
    mark(FormatRole::Line);
    auto a = make(NodeKind::Arm, current().span);
    if (at("else")) fail(current().span, "use '_' instead of 'else' for a switch catch-all", "E110");
    do {
      a->children.push_back(pattern());
    } while (eat(","));
    require("=>");
    auto previous = std::exchange(armExpression, true);
    a->tail = expression();
    armExpression = previous;
    n->children.push_back(a);
    if (!eat(",") && !at("}")) fail(current().span, "expected ',' after switch arm", "E110");
  }
  return n;
}

Ast Parser::selection() {
  auto token = require("select");
  auto result = make(NodeKind::Select, token.span);
  mark(FormatRole::Block);
  require("{");
  bool hasElse = false;
  while (!eat("}")) {
    mark(FormatRole::Line);
    auto arm = make(NodeKind::Arm, current().span);
    if (eat("else")) {
      if (hasElse) fail(arm->span, "select has more than one else arm", "E110");
      hasElse = true;
      arm->text = "else";
    } else {
      if (current().kind == TokenKind::Name && current(1).text == ":=") {
        auto binding = take();
        arm->names.push_back(binding.text);
        arm->bindingSpans.push_back(binding.span);
        require(":=");
      }
      auto call = expression(1, true);
      if (call->kind != NodeKind::Call) fail(call->span, "select arm must call recv, send, or after", "E110");
      // Retain the deferred operation's receiver marker and call-site span.
      arm->callableReceiver = call->text == "#" ? ParameterMode::Mut : ParameterMode::In;
      arm->argumentStart = call->text == "#" ? call->bindingSpans.front() : call->span;
      auto target = call->children[0];
      if (target->kind == NodeKind::Member && target->text == "recv" && call->children.size() == 1) {
        arm->text = "recv";
        arm->children.push_back(target->children[0]);
      } else if (target->kind == NodeKind::Member && target->text == "send" && call->children.size() == 2 &&
                 arm->names.empty()) {
        arm->text = "send";
        arm->children = {target->children[0], call->children[1]};
      } else if (target->kind == NodeKind::Name && target->text == "after" && call->children.size() == 2 &&
                 arm->names.empty()) {
        arm->text = "after";
        arm->children.push_back(call->children[1]);
      } else {
        fail(call->span, "invalid select arm", "E110");
      }
    }
    require("=>");
    auto previous = std::exchange(armExpression, true);
    arm->tail = expression();
    armExpression = previous;
    result->children.push_back(arm);
    if (!eat(",") && !at("}")) fail(current().span, "expected ',' after select arm", "E110");
  }
  if (result->children.empty()) fail(token.span, "select requires at least one arm", "E110");
  return result;
}

Ast Parser::lambda(bool excludeFields) {
  auto start = current();
  if (start.kind == TokenKind::Name && current(1).text == "=>") {
    take();
    require("=>");
    auto node = make(NodeKind::Lambda, start.span);
    node->parameters.push_back({start.text, start.span, nullptr, false});
    node->tail = expression(1, excludeFields);
    return node;
  }
  if (!at("[") && !at("(")) return nullptr;
  auto oldPos = pos;
  auto oldSplit = split;
  auto oldFormat = formatCheckpoint();
  auto node = make(NodeKind::Lambda, start.span);
  std::optional<Span> legacyCapture;
  try {
    if (eat("[")) {
      list("]", [&] {
        auto t = current();
        if (eat("move")) {
          auto id = name();
          node->children.push_back(
              make(NodeKind::Move, t.span, "", {make(NodeKind::Name, id.span, id.text)}));
        } else if (atWord("ref") && (current(1).kind == TokenKind::Name || current(1).text == "#")) {
          take();
          const auto mode = eat("#") ? "ref#" : "ref";
          auto id = name();
          node->children.push_back(
              make(NodeKind::Unary, t.span, mode, {make(NodeKind::Name, id.span, id.text)}));
        } else if (eat("&")) {
          name();
          legacyCapture = t.span;
        } else {
          auto id = name();
          node->children.push_back(make(NodeKind::Name, id.span, id.text));
        }
      });
    }
    require("(");
    std::size_t untyped = 0;
    list(")", [&] {
      auto param = name(true);
      node->parameters.push_back({param.text, param.span, nullptr, false});
      if (eat(":")) {
        auto t = parameterType();
        for (; untyped < node->parameters.size(); ++untyped)
          node->parameters[untyped].type = t;
      }
    });
    if (!at("=>")) {
      mark(FormatRole::SpaceBefore);
      node->type = type();
    }
    require("=>");
  } catch (const Diagnostic &) {
    pos = oldPos;
    split = oldSplit;
    restoreFormat(oldFormat);
    return nullptr;
  }
  if (legacyCapture)
    fail(*legacyCapture, "legacy closure capture; use 'ref name' or 'ref# name'", "E110");
  node->tail = expression(1, excludeFields);
  return node;
}

Ast Parser::interpolation(Token literal) {
  // Keep the source token opaque to the formatter. Parse each expression
  // with normal precedence and source spans, in the enclosing lexical scope.
  Parser fields(*literal.interpolation);
  fields.depth = depth;
  const auto span = literal.span;
  const auto local = " <interpolation " + std::to_string(depth) + ">";
  auto block = make(NodeKind::Block, span, "interpolation");
  auto module = make(NodeKind::Name, span, " <format>");
  auto builder = make(NodeKind::Member, span, "Interpolation", {module});
  auto init = make(NodeKind::Binding, span, "var", {make(NodeKind::Call, span, "", {builder})});
  init->names.push_back(local);
  init->bindingSpans.push_back(span);
  block->children.push_back(init);
  auto call = [&](Span at, std::string method, std::vector<Ast> args, bool writable) {
    auto member = make(NodeKind::Member, at, method, {make(NodeKind::Name, at, local)});
    args.insert(args.begin(), member);
    auto result = make(NodeKind::Call, at, writable ? "#" : "", std::move(args));
    if (writable) result->bindingSpans.push_back(at);
    return result;
  };
  for (;;) {
    auto text = fields.take();
    if (!text.text.empty())
      block->children.push_back(call(text.span, "literal", {make(NodeKind::Text, text.span, text.text)}, true));
    if (fields.current().kind == TokenKind::End) break;
    auto open = fields.require("{");
    auto value = fields.expression();
    std::string pattern = "{}";
    if (fields.eat(":")) pattern = "{:" + fields.take().text + "}";
    fields.require("}");
    auto append = call(open.span, "field", {make(NodeKind::Text, open.span, pattern), value}, true);
    auto yes = make(NodeKind::Block, open.span, "", {append});
    block->children.push_back(make(NodeKind::If, open.span, "",
                                   {call(open.span, "ready", {}, false), yes, nullptr}));
  }
  block->tail = call(span, "finish", {}, false);
  return block;
}

Ast Parser::primary(bool excludeFields) {
  auto t = current();
  if (t.interpolation) return interpolation(take());
  if (t.kind == TokenKind::Number || t.kind == TokenKind::Text || t.kind == TokenKind::Character) {
    take();
    auto k = t.kind == TokenKind::Number ? NodeKind::Number
             : t.kind == TokenKind::Text ? NodeKind::Text
                                         : NodeKind::Character;
    return make(k, t.span, t.text);
  }
  if (!patternOperand || !excludeFields)
    if (auto closure = lambda(excludeFields)) return closure;
  if (t.kind == TokenKind::Name && current(1).text == ":" &&
      current(2).text == "for") {
    auto label = take();
    require(":");
    auto result = loop();
    result->text = label.text;
    return result;
  }
  const auto next = current(1);
  if (atWord("ref") && next.text == "#")
    fail(t.span, "writable reference expressions have been removed; use 'ref# name = place' or 'raw place'",
         "E110");
  const bool placePrefix = next.kind == TokenKind::Name || next.text == "self" || next.text == "*";
  if (atWord("ref") && placePrefix)
    fail(t.span, "reference expressions have been removed; use 'ref name = place' or 'raw place'", "E110");
  if (atWord("raw") && (placePrefix || next.text == "(")) {
    take();
    return make(NodeKind::Unary, t.span, t.text, {expression(14, excludeFields)});
  }
  if (t.kind == TokenKind::Name || at("self")) {
    take();
    return make(NodeKind::Name, t.span, t.text);
  }
  if (eat("true") || eat("false")) return make(NodeKind::Boolean, t.span, t.text);
  if (eat("null")) return make(NodeKind::Null, t.span);
  if (at("{")) {
    if (current(1).kind == TokenKind::Name && current(2).text == ":") return fields();
    auto body = block();
    if (!body->tail && body->children.empty()) body->text = "{}";
    return body;
  }
  if (eat("(")) {
    auto n = expression();
    if (eat(")")) return n;
    require(",");
    std::vector<Ast> items{n};
    list(")", [&] { items.push_back(expression()); });
    return make(NodeKind::Tuple, t.span, "", std::move(items));
  }
  if (at("[")) {
    auto n = make(NodeKind::Array, t.span);
    n->type = type(true);
    if (n->type->kind != NodeKind::TypeArray) fail(t.span, "expected fixed array constructor", "E110");
    mark(FormatRole::TightBefore);
    require("{");
    n->children = args("}");
    return n;
  }
  if (eat("if")) {
    if (eat("let")) {
      auto binding = pattern();
      require("=");
      auto subject = expression(1, true);
      auto yes = make(NodeKind::Arm, binding->span, "", {binding});
      yes->tail = block();
      auto no = make(NodeKind::Arm, t.span, "", {make(NodeKind::PatternAny, t.span)});
      if (eat("else")) no->tail = at("if") ? expression(1, excludeFields) : block();
      else no->tail = make(NodeKind::Block, t.span);
      return make(NodeKind::Switch, t.span, "", {subject, yes, no});
    }
    auto cond = expression(1, true);
    if (!at("{")) fail(current().span, "if branch must be a block", "E110");
    auto yes = block();
    Ast no;
    if (eat("else")) {
      if (at("if")) no = expression(1, excludeFields);
      else {
        if (!at("{")) fail(current().span, "else branch must be a block or else if", "E110");
        no = block();
      }
    }
    return make(NodeKind::If, t.span, "", {cond, yes, no});
  }
  if (at("switch")) return match();
  if (at("for")) return loop();
  if (eat("unsafe")) return make(NodeKind::Unsafe, t.span, "", {block()});
  if (eat("move")) return make(NodeKind::Move, t.span, "", {expression(14, excludeFields)});
  if (at("yield")) fail(t.span, "yield must be a statement in a block", "E110");
  if (eat("return")) {
    auto n = make(NodeKind::Return, t.span);
    if (!at(";") && !at("}") && !at(",")) {
      n->children.push_back(expression());
      if (!armExpression && at(",")) fail(current().span, "return a tuple using parentheses", "E110");
    }
    return n;
  }
  if (eat("break") || eat("continue"))
    return make(t.text == "break" ? NodeKind::Break : NodeKind::Continue, t.span,
                current().kind == TokenKind::Name && !current().newline ? take().text : "");
  if (at("&"))
    fail(t.span, "unary '&' was removed; use 'raw place' for a raw address or bind the place with 'ref name = place'", "E110");
  if (at("!") || at("-") || at("~") || at("*")) {
    take();
    return make(NodeKind::Unary, t.span, t.text, {expression(14, excludeFields)});
  }
  if (eat("new")) {
    auto n = make(NodeKind::New, t.span);
    if (eat("(")) {
      n->tail = expression();
      require(")");
    }
    n->type = type();
    require("(");
    n->children = args(")");
    return n;
  }
  if (at("select")) return selection();
  fail(t.span, "expected an expression", "E110");
}

Ast Parser::postfix(Ast base, bool excludeFields) {
  for (;;) {
    auto t = current();
    if (eat("#")) {
      if (base->kind == NodeKind::Generic)
        fail(t.span, "write '#' before the generic arguments", "E110");
      if (at("<")) {
        auto arguments = genericArguments();
        arguments.insert(arguments.begin(), base);
        base = make(NodeKind::Generic, t.span, "", std::move(arguments));
      }
      auto opening = require("(");
      auto arguments = args(")");
      arguments.insert(arguments.begin(), base);
      base = make(NodeKind::Call, opening.span, "#", std::move(arguments));
      base->bindingSpans.push_back(t.span);
    } else if (eat("(")) {
      auto arguments = args(")");
      arguments.insert(arguments.begin(), base);
      base = make(NodeKind::Call, t.span, "", std::move(arguments));
    } else if (eat(".")) {
      auto member = (at("new") || at("select") || current().kind == TokenKind::Number) ? take() : name();
      base = make(NodeKind::Member, member.span, member.text, {base});
    } else if (eat("!") || eat("?")) {
      base = make(NodeKind::Unary, t.span, t.text == "!" ? "post!" : "post?", {base});
    } else if (eat("[")) {
      if (eat(":"))
        base = make(NodeKind::Slice, t.span, "", {base});
      else {
        auto index = expression();
        if (eat(",")) {
          auto tuple = make(NodeKind::Tuple, index->span, "", {index});
          do {
            tuple->children.push_back(expression());
          } while (eat(","));
          index = tuple;
        }
        base = make(index->kind == NodeKind::Binary && (index->text == ".." || index->text == "..=")
                        ? NodeKind::Slice
                        : NodeKind::Index,
                    t.span, "", {base, index});
      }
      require("]");
    } else if (!excludeFields && at("{") &&
               (base->kind == NodeKind::Name || base->kind == NodeKind::Member ||
                base->kind == NodeKind::Generic)) {
      base = fields(base);
    } else if (at("<") && (base->kind == NodeKind::Name || base->kind == NodeKind::Member)) {
      // An empty explicit list cannot be an ordered comparison either.
      auto next = current(1);
      if (next.kind == TokenKind::Punctuation && next.text.starts_with(">"))
        fail(next.span, "generic argument list requires at least one argument", "E110");
      auto oldPos = pos;
      auto oldSplit = split;
      auto oldFormat = formatCheckpoint();
      std::vector<Ast> types;
      try {
        types = genericArguments();
      } catch (const Diagnostic &) {
        pos = oldPos;
        split = oldSplit;
        restoreFormat(oldFormat);
        break;
      }
      if (types.empty() || !(at("(") || at("#") || at(".") || (!excludeFields && at("{")))) {
        pos = oldPos;
        split = oldSplit;
        restoreFormat(oldFormat);
        break;
      }
      types.insert(types.begin(), base);
      base = make(NodeKind::Generic, t.span, "", std::move(types));
    } else
      break;
  }
  return base;
}

Ast Parser::expression(int minimum, bool excludeFields) {
  Nest nesting(*this);
  const bool grouped = at("(");
  auto left = primary(excludeFields);
  if (left->kind != NodeKind::Return && left->kind != NodeKind::Break && left->kind != NodeKind::Continue &&
      left->kind != NodeKind::For && left->kind != NodeKind::ForIn && (left->kind != NodeKind::If || grouped))
    left = postfix(left, excludeFields);
  // Only operators consumed in this invocation may form a chain.
  // A parenthesized subtree arrives from primary() as a completed operand.
  int previousPrecedence = 0;
  for (;;) {
    auto t = current();
    auto op = std::ranges::find(operators, t.text, &Operator::text);
    if (op == std::end(operators) || op->precedence < minimum || t.kind == TokenKind::Text) break;
    take();
    auto p = op->precedence;
    std::string binder;
    Span binderSpan;
    if (p == 1 && at("(") && current(1).kind == TokenKind::Name && current(2).text == ")" &&
        current(3).text == "{") {
      take();
      auto binding = name();
      binder = binding.text;
      binderSpan = binding.span;
      require(")");
    }
    auto right = expression(p <= 2 ? p : p + 1, excludeFields);
    if (p == orderedPrecedence) {
      if (previousPrecedence != p || left->kind != NodeKind::Compare)
        left = make(NodeKind::Compare, t.span, "", {left});
      left->children.push_back(right);
      left->names.push_back(t.text);
      left->bindingSpans.push_back(t.span);
    } else {
      if ((p == equalityPrecedence || p == rangePrecedence) && previousPrecedence == p)
        fail(t.span, "operator cannot be chained", "E110");
      left = make(NodeKind::Binary, t.span, t.text, {left, right});
      if (!binder.empty()) {
        left->names.push_back(binder);
        left->bindingSpans.push_back(binderSpan);
      }
    }
    previousPrecedence = p;
  }
  return left;
}

void show(const Ast &node, unsigned indent) {
  if (!node) return;
  std::cout << std::string(indent, ' ');
  if (node->kind == NodeKind::Yield) std::cout << "yield";
  else std::cout << static_cast<int>(node->kind);
  if (!node->text.empty()) std::cout << ' ' << node->text;
  for (const auto &n : node->names)
    std::cout << ' ' << n;
  std::cout << '\n';
  for (const auto &c : node->children)
    show(c, indent + 2);
  if (node->tail) {
    std::cout << std::string(indent + 2, ' ') << "tail\n";
    show(node->tail, indent + 4);
  }
}
} // namespace

File parseForFormat(const Source &source, const std::vector<Token> &tokens,
                    std::vector<FormatEvent> &events) {
  events.clear();
  validateIndexedTokens(source, tokens);
  return Parser(tokens, &events).file();
}

File parse(const Source &source) {
  return Parser(lex(source)).file();
}

File parse(const Source &source, std::vector<Token> tokens) {
  if (tokens.empty()) return parse(source);
  validateIndexedTokens(source, tokens);
  return Parser(std::move(tokens)).file();
}

void printAst(const File &file) {
  if (!file.package.empty()) std::cout << "package " << file.package << '\n';
  for (const auto &d : file.declarations) {
    std::cout << (d.generator ? "generator " : "") << d.name << '\n';
    show(d.body, 2);
  }
}
} // namespace vqr
