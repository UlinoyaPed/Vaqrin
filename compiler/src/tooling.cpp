#include "tooling.hpp"
#include "syntax.hpp"

#include <llvm/ADT/SmallString.h>
#include <llvm/Support/FileSystem.h>
#include <llvm/Support/JSON.h>
#include <llvm/Support/MemoryBuffer.h>
#include <llvm/Support/raw_ostream.h>

#include <algorithm>
#include <charconv>
#include <iostream>
#include <map>
#include <optional>
#include <set>
#include <utility>

namespace vqr {
namespace fs = std::filesystem;

Source readSource(const fs::path &path, const fs::path &contents) {
  auto input = llvm::MemoryBuffer::getFile(contents.string());
  if (!input) fail({}, contents.string() + ": " + input.getError().message(), "E301");
  return {path.string(), (*input)->getBuffer().str()};
}

Source readStdinSource() {
  auto input = llvm::MemoryBuffer::getSTDIN();
  if (!input) fail({}, input.getError().message(), "E301");
  return {"<stdin>", (*input)->getBuffer().str()};
}

namespace {

std::pair<int64_t, int64_t> position(std::string_view bytes, std::size_t offset) {
  int64_t line = 0, column = 0;
  for (std::size_t i = 0; i < std::min(offset, bytes.size()); ++i) {
    auto byte = static_cast<unsigned char>(bytes[i]);
    if (byte == '\r' || byte == '\n') {
      if (byte == '\n' && i > 0 && bytes[i - 1] == '\r') continue;
      ++line;
      column = 0;
    } else if ((byte & 0xc0) != 0x80) {
      column += byte >= 0xf0 ? 2 : 1;
    }
  }
  return {line, column};
}

char closing(char opener) {
  switch (opener) {
  case '{': return '}';
  case '(': return ')';
  case '[': return ']';
  default: return '\0';
  }
}

struct Layout {
  std::set<std::size_t> operators;
  std::set<std::size_t> prefixes;
  std::set<std::size_t> tightBefore;
  std::set<std::size_t> spaceBefore;
  std::set<std::size_t> blocks;
  std::map<std::size_t, unsigned> lines;
  std::set<std::size_t> followingBounds;
  std::set<std::size_t> referenceMarkers;
  std::set<std::size_t> receiverMarkers;
  std::set<std::size_t> movePrefixes;
  std::set<std::size_t> propagationSuffixes;
  std::map<std::size_t, std::size_t> simpleMoveOperands;

  void visit(const Ast &node) {
    if (!node) return;
    if (node->kind == NodeKind::Binary && node->text != ".." && node->text != "..=")
      operators.insert(node->span.begin);
    if (node->kind == NodeKind::Assign && node->children.size() == 2)
      operators.insert(node->span.begin);
    if (node->kind == NodeKind::Compare)
      for (auto span : node->bindingSpans) operators.insert(span.begin);
    if (node->kind == NodeKind::Index || node->kind == NodeKind::Slice)
      tightBefore.insert(node->span.begin);
    if (node->kind == NodeKind::Fields && node->children.size() > node->names.size())
      tightBefore.insert(node->span.begin);
    if ((node->kind == NodeKind::Unary &&
         (node->text == "!" || node->text == "-" || node->text == "~" || node->text == "*")) ||
        (node->kind == NodeKind::TypePrefix &&
         (node->text == "!" || node->text == "?" || node->text == "^" ||
          node->text == "*" || node->text == "*const")))
      prefixes.insert(node->span.begin);
    if (node->kind == NodeKind::Call && node->text == "#")
      receiverMarkers.insert(node->bindingSpans.front().begin);
    if (node->kind == NodeKind::Unary && (node->text == "post!" || node->text == "post?"))
      propagationSuffixes.insert(node->span.begin);
    if (node->kind == NodeKind::Move) {
      movePrefixes.insert(node->span.begin);
      const auto &operand = node->children.front();
      if (operand->kind == NodeKind::Name) simpleMoveOperands.emplace(node->span.begin, operand->span.begin);
    }
    for (const auto &child : node->children) visit(child);
    for (const auto &parameter : node->parameters) visit(parameter.type);
    visit(node->type);
    visit(node->tail);
  }

  void visit(const Decl &decl) {
    visit(decl.type);
    visit(decl.body);
    for (const auto &parameter : decl.params) visit(parameter.type);
    for (const auto &parameter : decl.generics) {
      visit(parameter.type);
      if (parameter.comptime || !parameter.type) continue;
      for (auto bound = parameter.type; bound; bound = bound->tail) {
        if (bound != parameter.type) followingBounds.insert(bound->span.begin);
      }
    }
    for (const auto &attribute : decl.attributes)
      for (const auto &type : attribute.types) visit(type);
    for (const auto &init : decl.initializers) visit(init.second);
    for (const auto &member : decl.members) visit(member);
    for (const auto &member : decl.otherwise) visit(member);
  }
};

bool horizontal(std::string_view gap) { return gap.find_first_not_of(" \t") == gap.npos; }

bool punctuation(const Token &token, std::string_view spelling) {
  return token.kind == TokenKind::Punctuation && token.text == spelling;
}

bool word(const Token &token) {
  return token.kind == TokenKind::Name || token.kind == TokenKind::Keyword;
}

std::string_view spelling(const Source &source, const Token &token) {
  return std::string_view(source.bytes).substr(token.span.begin, token.span.end - token.span.begin);
}

// A grammar role decides the normal gap. Lexical maximal munch is checked
// separately; changing indentation must never turn ! = into !=, or > > into >>.
std::string_view tokenGap(const Token &prior, const Token &next, const Layout &layout) {
  const auto is = [&](std::string_view s) { return punctuation(next, s); };
  const auto was = [&](std::string_view s) { return punctuation(prior, s); };
  if (layout.spaceBefore.contains(next.span.begin)) return " ";
  if (word(prior) && prior.text == "operator") return " ";
  if (is(";") && word(prior) && prior.text == "for") return " ";
  if (is(")") || is("]") || is("}") || is(",") || is(";") || is(".") || is("++") || is("--"))
    return "";
  if (layout.referenceMarkers.contains(next.span.begin) ||
      layout.receiverMarkers.contains(next.span.begin) ||
      layout.propagationSuffixes.contains(next.span.begin))
    return "";
  if (was("(") || was("[") || was("{") || was(".")) return "";
  if (layout.operators.contains(prior.span.begin) || layout.operators.contains(next.span.begin) ||
      is("=>") || was("=>")) return " ";
  if (layout.referenceMarkers.contains(prior.span.begin)) return " ";
  if (layout.receiverMarkers.contains(prior.span.begin))
    return is("(") || is("<") ? "" : " ";
  if (layout.tightBefore.contains(next.span.begin)) return "";
  if (layout.blocks.contains(next.span.begin)) return " ";
  if (was(",") || was(";") || was(":")) return " ";
  if (is(":")) return "";
  if (layout.movePrefixes.contains(prior.span.begin)) return " ";
  if (layout.prefixes.contains(prior.span.begin)) return "";
  if (was("#")) return "";
  if (is("<") || was("<") ||
      (next.kind == TokenKind::Punctuation && next.text.starts_with(">")) ||
      is("...") || is("..") || is("..=") || was("..") || was("..=") ||
      is("/") || was("/")) return "";
  if (is("(")) {
    // Control and value-prefix words are not calls. Actual invocation,
    // function signatures and generic/receiver suffixes remain tight.
    if (word(prior)) {
      for (auto keyword : {"if", "for", "switch", "select", "return", "yield",
                           "catch", "orelse", "in", "mut", "move", "raw", "defer", "import", "let"})
        if (prior.text == keyword) return " ";
    }
    return "";
  }
  if (is("#")) return "";
  return " ";
}

std::string_view safeGap(const Source &source, const std::vector<Token> &tokens,
                         std::size_t index, const Layout &layout) {
  const auto &prior = tokens[index - 1], &next = tokens[index];
  auto gap = tokenGap(prior, next, layout);
  if (!gap.empty()) return gap;
  if (prior.kind == TokenKind::Number && punctuation(next, ".") &&
      (index < 2 || !punctuation(tokens[index - 2], ".")) &&
      index + 1 < tokens.size() && tokens[index + 1].kind == TokenKind::Number)
    return " "; // avoid converting numeric tuple selection into a float literal
  if (prior.span.end == next.span.begin || prior.kind != TokenKind::Punctuation ||
      next.kind != TokenKind::Punctuation) return gap;
  Source joined{"<format-token-pair>", std::string(spelling(source, prior)) + std::string(spelling(source, next))};
  try {
    auto pair = lex(joined);
    if (pair.size() == 3 && pair[0].kind == prior.kind && pair[0].text == prior.text &&
        pair[1].kind == next.kind && pair[1].text == next.text) return gap;
  } catch (const Diagnostic &) {
    // The joined spelling may itself be an obsolete or invalid operator.
  }
  return " ";
}

std::optional<std::string> simplifyMoveOperandGroups(const Source &source,
                                                     const std::vector<Token> &tokens,
                                                     const Layout &layout) {
  std::optional<std::string> code;
  auto sameLine = [&](std::size_t left) {
    auto end = tokens[left].span.end;
    return horizontal(std::string_view(source.bytes).substr(end, tokens[left + 1].span.begin - end));
  };
  for (std::size_t i = tokens.size(); i-- > 0;) {
    auto operand = layout.simpleMoveOperands.find(tokens[i].span.begin);
    if (operand == layout.simpleMoveOperands.end() || i + 1 >= tokens.size()) continue;
    auto name = i + 1;
    while (name + 1 < tokens.size() && tokens[name].text == "(" && sameLine(name - 1)) ++name;
    auto groups = name - i - 1;
    if (!groups || tokens[name].span.begin != operand->second || !sameLine(name - 1) ||
        groups >= tokens.size() - name)
      continue;
    auto close = name;
    while (close < name + groups && tokens[close + 1].text == ")" && sameLine(close)) ++close;
    if (close != name + groups) continue;
    if (!code) code = source.bytes;
    code->replace(tokens[i].span.end, tokens[close].span.end - tokens[i].span.end, " " + std::string(spelling(source, tokens[name])));
  }
  return code;
}

// Compare syntax without source offsets. Newlines can affect attributes and
// labeled jumps, so token equality alone is not a sufficient safety check.
bool sameAst(const Ast &left, const Ast &right);
bool sameParameters(const std::vector<Parameter> &left, const std::vector<Parameter> &right) {
  if (left.size() != right.size()) return false;
  for (std::size_t i = 0; i < left.size(); ++i)
    if (left[i].name != right[i].name || left[i].comptime != right[i].comptime ||
        left[i].pack != right[i].pack || !sameAst(left[i].type, right[i].type)) return false;
  return true;
}
bool sameNodes(const std::vector<Ast> &left, const std::vector<Ast> &right) {
  if (left.size() != right.size()) return false;
  for (std::size_t i = 0; i < left.size(); ++i)
    if (!sameAst(left[i], right[i])) return false;
  return true;
}
bool sameAst(const Ast &left, const Ast &right) {
  if (!left || !right) return !left && !right;
  return left->kind == right->kind && left->text == right->text && left->names == right->names &&
      left->iterationBinding == right->iterationBinding && left->callableReceiver == right->callableReceiver &&
      left->comptimeIteration == right->comptimeIteration &&
      sameParameters(left->parameters, right->parameters) &&
      sameNodes(left->children, right->children) && sameAst(left->type, right->type) &&
      sameAst(left->tail, right->tail);
}
bool sameDeclarations(const std::vector<Decl> &left, const std::vector<Decl> &right) {
  if (left.size() != right.size()) return false;
  for (std::size_t i = 0; i < left.size(); ++i) {
    const auto &a = left[i], &b = right[i];
    if (a.kind != b.kind || a.name != b.name || a.visible != b.visible || a.external != b.external ||
        a.exported != b.exported || a.readOnly != b.readOnly || a.comptime != b.comptime ||
        a.unsafe != b.unsafe || a.associated != b.associated || a.embed != b.embed ||
        a.generator != b.generator || a.consumingReceiver != b.consumingReceiver ||
        a.borrowSource != b.borrowSource || !sameAst(a.type, b.type) || !sameAst(a.body, b.body) ||
        !sameParameters(a.params, b.params) || !sameParameters(a.generics, b.generics) ||
        a.attributes.size() != b.attributes.size() || a.initializers.size() != b.initializers.size() ||
        !sameDeclarations(a.members, b.members) || !sameDeclarations(a.otherwise, b.otherwise))
      return false;
    for (std::size_t j = 0; j < a.attributes.size(); ++j)
      if (a.attributes[j].name != b.attributes[j].name || a.attributes[j].value != b.attributes[j].value ||
          !sameNodes(a.attributes[j].types, b.attributes[j].types)) return false;
    for (std::size_t j = 0; j < a.initializers.size(); ++j)
      if (a.initializers[j].first != b.initializers[j].first ||
          !sameAst(a.initializers[j].second, b.initializers[j].second)) return false;
  }
  return true;
}
bool sameSyntax(const File &a, const File &b) {
  if (a.package != b.package || a.imports.size() != b.imports.size()) return false;
  for (std::size_t i = 0; i < a.imports.size(); ++i)
    if (a.imports[i].path != b.imports[i].path || a.imports[i].alias != b.imports[i].alias ||
        a.imports[i].filePath != b.imports[i].filePath) return false;
  return sameDeclarations(a.declarations, b.declarations);
}

struct SourcePrinter {
  std::string out;

  void newline(unsigned count = 1) {
    if (out.empty()) return;
    unsigned present = 0;
    for (std::size_t i = out.size(); i && out[i - 1] == '\n'; --i) ++present;
    if (present < count) out.append(count - present, '\n');
  }
  void space() {
    if (!out.empty() && out.back() != '\n' && out.back() != ' ' && out.back() != '\t')
      out.push_back(' ');
  }
  void write(std::string_view bytes, std::size_t depth) {
    if (bytes.empty()) return;
    if (out.empty() || out.back() == '\n') out.append(depth * 4, ' ');
    out.append(bytes);
  }

  // Preserve exact comment bytes and order, including multiline comment
  // interiors. Source newlines only influence comment attachment, never
  // ordinary token layout. A trailing comment stays with its preceding token.
  void gap(std::string_view bytes, unsigned lines, std::string_view normal,
           std::size_t depth, bool eof) {
    std::size_t i = 0;
    bool hadComment = false;
    while (i < bytes.size()) {
      auto start = bytes.find_first_not_of(" \t\r\n\f\v", i);
      if (start == bytes.npos) break;
      bool standalone = out.empty() ||
          bytes.substr(i, start - i).find_first_of("\r\n") != bytes.npos;
      bool line = bytes.substr(start).starts_with("//");
      auto end = line ? bytes.find_first_of("\r\n", start + 2) : bytes.find("*/", start + 2);
      if (end == bytes.npos) end = bytes.size();
      else if (!line) end += 2;
      if (standalone) {
        newline(std::max(1u, lines));
        lines = 1;
      } else {
        space();
      }
      write(bytes.substr(start, end - start), depth);
      hadComment = true;
      if (line) {
        newline();
        lines = std::max(1u, lines);
      }
      i = end;
    }
    if (eof) {
      newline();
      return;
    }
    if (hadComment && bytes.substr(i).find_first_of("\r\n") != bytes.npos)
      lines = std::max(1u, lines);
    if (lines) newline(lines);
    else if (hadComment || !normal.empty()) space();
  }
};

std::string format(const Source &source) {
  auto tokens = lex(source);
  std::vector<FormatEvent> events;
  const auto file = parseForFormat(source, tokens, events);
  Layout layout;
  for (const auto &decl : file.declarations) layout.visit(decl);
  for (auto event : events) {
    switch (event.role) {
    case FormatRole::Block: layout.blocks.insert(event.offset); break;
    case FormatRole::Line: layout.lines[event.offset] = std::max(1u, layout.lines[event.offset]); break;
    case FormatRole::Blank: layout.lines[event.offset] = 2; break;
    case FormatRole::TightBefore: layout.tightBefore.insert(event.offset); break;
    case FormatRole::SpaceBefore: layout.spaceBefore.insert(event.offset); break;
    }
  }
  if (auto simplified = simplifyMoveOperandGroups(source, tokens, layout)) {
    Source replacement{source.path, std::move(*simplified)};
    try {
      if (!sameSyntax(file, parse(replacement)))
        fail(file.span, "formatter move normalization changed syntax", "E302");
      return format(replacement);
    } catch (const Diagnostic &error) {
      if (error.span.source == &replacement)
        fail(file.span, "formatter move normalization failed: " + std::string(error.what()), "E302");
      throw;
    }
  }
  for (std::size_t i = 0; i < tokens.size(); ++i) {
    const auto &token = tokens[i];
    if (i && punctuation(token, "#") && word(tokens[i - 1]) && tokens[i - 1].text == "ref")
      layout.referenceMarkers.insert(token.span.begin);
    if (i && punctuation(token, "#") && word(tokens[i - 1]) &&
        (tokens[i - 1].text == "func" || tokens[i - 1].text == "method"))
      layout.receiverMarkers.insert(token.span.begin);
    if (punctuation(token, "=") || punctuation(token, ":="))
      layout.operators.insert(token.span.begin);
    if (punctuation(token, "+") && i + 1 < tokens.size() &&
        layout.followingBounds.contains(tokens[i + 1].span.begin))
      layout.operators.insert(token.span.begin);
  }
  struct Frame { char closer; std::size_t index; bool block; };
  std::vector<Frame> stack;
  SourcePrinter printer;
  std::size_t previous = 0;
  std::string_view code = source.bytes;
  for (std::size_t i = 0; i < tokens.size(); ++i) {
    const auto &token = tokens[i];
    auto trivia = code.substr(previous, token.span.begin - previous);
    bool eof = token.kind == TokenKind::End;
    auto character = token.kind == TokenKind::Punctuation && token.text.size() == 1 ? token.text.front() : '\0';
    bool closes = !stack.empty() && character == stack.back().closer;
    unsigned lines = 0;
    if (auto it = layout.lines.find(token.span.begin); it != layout.lines.end()) lines = it->second;
    if (!stack.empty() && stack.back().block) {
      bool empty = closes && stack.back().index + 1 == i && trivia.find_first_of("/") == trivia.npos;
      if (!empty && (closes || stack.back().index + 1 == i)) lines = std::max(1u, lines);
    }
    auto gap = i && !eof ? safeGap(source, tokens, i, layout) : std::string_view{};
    printer.gap(trivia, lines, gap, stack.size(), eof);
    if (eof) break;
    if (closes) stack.pop_back();
    printer.write(spelling(source, token), stack.size());
    if (auto closer = closing(character))
      stack.push_back({closer, i, layout.blocks.contains(token.span.begin)});
    previous = token.span.end;
  }
  Source rendered{source.path, std::move(printer.out)};
  try {
    auto result = lex(rendered);
    if (tokens.size() != result.size())
      fail(file.span, "formatter changed token count", "E302");
    for (std::size_t i = 0; i < tokens.size(); ++i)
      if (tokens[i].kind != result[i].kind || tokens[i].text != result[i].text ||
          spelling(source, tokens[i]) != spelling(rendered, result[i]))
        fail(tokens[i].span, "formatter changed token spelling or boundary", "E302");
    if (!sameSyntax(file, parse(rendered)))
      fail(file.span, "formatter changed parsed syntax", "E302");
  } catch (const Diagnostic &error) {
    // A diagnostic from the temporary output must not retain a dangling
    // Source pointer; report the original file and leave it untouched.
    if (error.span.source == &rendered)
      fail(file.span, "formatter produced invalid syntax: " + std::string(error.what()), "E302");
    throw;
  }
  return std::move(rendered.bytes);
}

void replaceSource(const fs::path &path, const std::string &formatted) {
  if (fs::is_symlink(path)) fail({}, "format --write requires a regular source path", "E302");
  auto permissions = fs::status(path).permissions();
  llvm::SmallString<256> temp;
  int fd;
  if (auto error = llvm::sys::fs::createUniqueFile((path.parent_path() / ".vaqrin-format-%%%%%%").string(), fd, temp))
    fail({}, error.message(), "E302");
  auto temporary = fs::path(temp.str().str());
  std::error_code error;
  {
    llvm::raw_fd_ostream output(fd, true);
    output << formatted;
    output.close();
    if (output.has_error()) {
      error = output.error();
      output.clear_error();
    }
  }
  if (!error) fs::permissions(temporary, permissions, error);
  if (!error) fs::rename(temporary, path, error);
  if (error) {
    std::error_code ignored;
    fs::remove(temporary, ignored);
    fail({}, error.message(), "E302");
  }
}

} // namespace

void printJsonDiagnostic(const Diagnostic &error) {
  llvm::json::Object item{{"code", error.code}, {"message", error.what()}};
  if (const auto *source = error.span.source) {
    const auto [line, column] = position(source->bytes, error.span.begin);
    const auto [endLine, endColumn] = position(source->bytes, error.span.end);
    item["path"] = source->path;
    item["range"] = llvm::json::Object{
        {"start", llvm::json::Object{{"line", line}, {"character", column}}},
        {"end", llvm::json::Object{{"line", endLine}, {"character", endColumn}}}};
  }
  llvm::errs() << llvm::json::Value(std::move(item)) << '\n';
}

int formatCommand(int argc, char **argv) {
  Source source;
  const bool jsonDiagnostics = std::any_of(
      argv + 2, argv + argc, [](const char *arg) { return std::string_view(arg) == "--diagnostics=json"; });
  try {
    enum class Mode { Print, Check, Write };
    Mode mode = Mode::Print;
    std::vector<fs::path> paths;
    for (int i = 2; i < argc; ++i) {
      std::string_view arg(argv[i]);
      if (arg == "--help" || arg == "-h") {
        llvm::outs() << "usage: vaqc fmt [--check | --write] FILE...\n"
                        "       vaqc fmt [--diagnostics=json] -\n";
        return 0;
      } else if (arg == "--diagnostics=json") {
        continue;
      } else if (arg == "--use-tabs") {
        // Legacy compatibility option; canonical formatting ignores editor style.
      } else if (arg.starts_with("--tab-size=")) {
        auto value = arg.substr(11);
        unsigned legacyWidth = 0;
        auto [end, error] = std::from_chars(value.data(), value.data() + value.size(), legacyWidth);
        if (error != std::errc{} || end != value.data() + value.size() || legacyWidth < 1 ||
            legacyWidth > 32)
          fail({}, "format tab size must be an integer from 1 to 32", "E300");
      } else if (arg == "--check" || arg == "--write" || arg == "-w") {
        if (mode != Mode::Print) fail({}, "format modes are mutually exclusive", "E300");
        mode = arg == "--check" ? Mode::Check : Mode::Write;
      } else if (!arg.starts_with('-') || arg == "-") {
        paths.emplace_back(arg);
      } else {
        fail({}, "unknown format option '" + std::string(arg) + "'", "E300");
      }
    }
    if (paths.empty() || (mode == Mode::Print && paths.size() != 1))
      fail({}, "usage: vaqc fmt [--check | --write] FILE... | vaqc fmt -", "E300");
    bool changed = false;
    for (const auto &path : paths) {
      if (path == "-") {
        if (mode != Mode::Print) fail({}, "stdin requires stdout format mode", "E300");
        source = readStdinSource();
      } else {
        if (path.extension() != ".vqr") fail({}, "format requires .vqr source files", "E300");
        source = readSource(path, path);
      }
      const auto formatted = format(source);
      if (mode == Mode::Print) {
        llvm::outs() << formatted;
      } else if (formatted != source.bytes) {
        changed = true;
        if (mode == Mode::Check) llvm::errs() << path.string() << " needs formatting\n";
        else replaceSource(path, formatted);
      }
    }
    return mode == Mode::Check && changed ? 1 : 0;
  } catch (const Diagnostic &error) {
    if (jsonDiagnostics)
      printJsonDiagnostic(error);
    else
      printDiagnostic(error);
  } catch (const fs::filesystem_error &error) {
    std::cerr << "vaqc: error[E301]: " << error.what() << '\n';
  }
  return 1;
}

} // namespace vqr
