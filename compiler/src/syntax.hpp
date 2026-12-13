#pragma once

#include "source.hpp"

#include <memory>
#include <vector>

namespace vqr {

enum class NodeKind {
  Name,
  Number,
  Text,
  Character,
  Boolean,
  Null,
  Tuple,
  Array,
  Fields,
  Block,
  Unary,
  Binary,
  Compare,
  Call,
  Lambda,
  Member,
  Index,
  Slice,
  Generic,
  If,
  Switch,
  Select,
  Arm,
  Return,
  Break,
  Continue,
  Unsafe,
  Move,
  New,
  Binding,
  Assign,
  Discard,
  Drop,
  For,
  ForIn,
  PatternName,
  PatternRef,
  PatternMutRef,
  PatternIndirect,
  PatternCase,
  PatternTuple,
  PatternValue,
  PatternAny,
  TypeName,
  TypeArray,
  TypeTuple,
  TypePrefix,
  TypeFunction,
  Defer,
  Yield,
  Argument,
  PackExpansion
};

struct Node;
using Ast = std::shared_ptr<Node>;
enum class ParameterMode { Value, In, Mut, Move, Owned };

inline bool owningParameterMode(ParameterMode mode) {
  return mode == ParameterMode::Move || mode == ParameterMode::Owned;
}
enum class IterationBinding { Value, Shared, Exclusive };
inline ParameterMode parameterMode(const Ast &syntax);
struct Parameter {
  std::string name;
  Span span;
  Ast type;
  bool comptime = false;
  bool pack = false;
};
struct Node {
  NodeKind kind;
  Span span;
  std::string text;
  std::vector<Ast> children;
  std::vector<std::string> names;
  std::vector<Parameter> parameters;
  Ast type;
  Ast tail;
  std::vector<Span> bindingSpans;
  IterationBinding iterationBinding = IterationBinding::Value;
  ParameterMode callableReceiver = ParameterMode::In;
  Span argumentStart{};
  bool comptimeIteration = false;
};

inline ParameterMode parameterMode(const Ast &syntax) {
  if (!syntax || syntax->kind != NodeKind::TypePrefix) return ParameterMode::Value;
  if (syntax->text == "in") return ParameterMode::In;
  if (syntax->text == "mut") return ParameterMode::Mut;
  if (syntax->text == "move") return ParameterMode::Move;
  if (syntax->text == "owned") return ParameterMode::Owned;
  return ParameterMode::Value;
}

inline ParameterMode argumentMode(const Ast &syntax) {
  if (syntax->kind != NodeKind::Argument) return ParameterMode::Value;
  return syntax->text == "mut" ? ParameterMode::Mut : ParameterMode::In;
}

inline const Ast &argumentExpression(const Ast &syntax) {
  return syntax->kind == NodeKind::Argument ? syntax->children.front() : syntax;
}

inline bool argumentModeMatches(const Ast &syntax, ParameterMode parameter) {
  const auto declared = argumentMode(syntax);
  if (parameter == ParameterMode::Mut) return declared == ParameterMode::Mut;
  return declared == ParameterMode::Value || declared == parameter;
}

[[noreturn]] inline void rejectArgumentMode(const Ast &syntax) {
  if (syntax->kind != NodeKind::Argument)
    fail(syntax->argumentStart.source ? syntax->argumentStart : syntax->span,
         "writable argument must be marked 'mut'", "E230");
  fail(syntax->span, "explicit '" + syntax->text + "' argument requires a matching parameter mode", "E230");
}

struct Attribute {
  std::string name;
  Span span;
  std::string value;
  std::vector<Ast> types{};
};

enum class DeclKind { Function, Global, Alias, Error, Enum, Class, Interface, Field, Variant, Conditional };
struct Decl {
  DeclKind kind;
  Span span, nameSpan;
  std::string name;
  Ast type, body;
  std::vector<Parameter> params;
  std::vector<Parameter> generics;
  std::vector<Attribute> attributes;
  std::vector<Decl> members, otherwise;
  std::vector<std::pair<std::string, Ast>> initializers;
  bool visible = false;
  bool external = false;
  bool exported = false;
  bool readOnly = false;
  bool comptime = false;
  bool unsafe = false;
  bool associated = false;
  bool embed = false;
  bool generator = false;
  bool consumingReceiver = false;
  std::string borrowSource;
  // Compiler-generated metadata on arity-specialized declarations only.
  std::string expandedPackName;
  std::vector<std::string> expandedPackElements;
  Ast expandedPackType;
};

inline bool hasTypePack(const Decl &d) {
  return !d.generics.empty() && d.generics.back().pack;
}

inline bool hasValuePack(const Decl &d) {
  return !d.params.empty() && d.params.back().pack;
}

inline bool acceptsArity(const Decl &d, std::size_t count) {
  return hasValuePack(d) ? count >= d.params.size() - 1 : count == d.params.size();
}

struct Import {
  bool filePath = false;
  std::string path, alias;
  Span span;
};
struct File {
  std::string package, module;
  Span span;
  std::vector<Import> imports;
  std::vector<Decl> declarations;
  bool standard = false;
  bool anonymous = false;
  bool selected = false;
  bool explicitInput = false;
  std::string identity;
};

// Formatting consumes parser-confirmed layout boundaries, not the source's
// original line breaks. These events are ephemeral and never enter AST caches.
enum class FormatRole { Block, Line, Blank, TightBefore, SpaceBefore };
struct FormatEvent {
  FormatRole role;
  std::size_t offset;
};
File parseForFormat(const Source &source, const std::vector<Token> &tokens,
                    std::vector<FormatEvent> &events);
File parse(const Source &source);
File parse(const Source &source, std::vector<Token> tokens);
void deriveSerde(File &file);
void printAst(const File &file);
} // namespace vqr
