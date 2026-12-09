(keyword) @keyword
(boolean) @boolean
(null_literal) @constant.builtin
(attribute) @attribute
(number) @number
[(string) (character)] @string
(escape) @string.escape
[(line_comment) (block_comment)] @comment
(operator) @operator
(delimiter) @punctuation.delimiter
(bracket) @punctuation.bracket
(identifier) @variable

(source_file (identifier) @type . (aggregate_fields))
(field_value (identifier) @type . (aggregate_fields))
(aggregate_fields ["{" "}"] @punctuation.bracket)
(aggregate_fields "," @punctuation.delimiter)
(aggregate_field name: (identifier) @property ":" @punctuation.delimiter)
(field_group ["(" ")" "[" "]" "{" "}"] @punctuation.bracket)

(package_declaration "package" @keyword name: (identifier) @variable.special)
(import_declaration "import" @keyword ["(" ")"] @punctuation.bracket)
(import_declaration "," @punctuation.delimiter)
(import_path (identifier) @variable.special)
(import_path "/" @punctuation.delimiter)
(import_item "as" @keyword alias: (identifier) @variable.special)

(source_file (identifier) @function . (bracket "("))
(source_file (keyword "const") . (identifier) @constant)
(source_file (keyword ["func" "method" "generator"]) . (identifier) @function)
(source_file (keyword ["func" "method"]) . (operator "#") . (identifier) @function)
(source_file (keyword ["class" "interface" "enum" "type" "error"]) . (identifier) @type)
((source_file (identifier) @type.builtin)
 (#match? @type.builtin "^([iu][1-9][0-9]*|isize|usize|f16|f32|f64|bool|char|str|string|void|never|ErrorId|Self|c_int|c_char)$"))

; These words remain identifiers outside the syntax that introduces them.
((source_file (keyword "if") . (identifier) @keyword)
 (#eq? @keyword "let"))
((source_file (keyword "for") . (identifier) @keyword .
  [(identifier) (boolean) (null_literal) (number) (string) (character)
   (keyword "_") (operator "=") (bracket "(")])
 (#eq? @keyword "let"))

; A writable parameter mode occurs between its colon and the data type.
((source_file (delimiter ":") . (identifier) @keyword .
  [(identifier) (operator ["*" "^" "?" "!"]) (bracket ["[" "("]) (keyword "func")])
 (#eq? @keyword "mut"))

((source_file (delimiter ":") . (identifier) @keyword .
  [(identifier) (operator ["*" "^" "?" "!"]) (bracket ["[" "("]) (keyword "func")])
 (#eq? @keyword "owned"))

; Fixed aliases, reference patterns, iteration and captures. A following
; delimiter distinguishes the binder from ordinary identifiers and expressions.
((source_file
  [(bracket ["{" "(" "["]) (delimiter ["," ";"]) (keyword "for")] .
  [(line_comment) (block_comment)]* . (identifier) @keyword . (operator "#")? .
  (identifier) . [(operator "=") (keyword "in") (bracket [")" "]"]) (delimiter ",")])
 (#eq? @keyword "ref"))

; Raw address expressions accept a place name, self, or an explicit dereference.
((source_file
  [(bracket ["(" "[" "{"]) (delimiter ["," ";"])
   (operator ["=" ":=" "=>"]) (keyword ["return" "yield" "orelse" "catch"])] .
  [(line_comment) (block_comment)]* . (identifier) @keyword . [(identifier) (keyword "self") (operator "*")])
 (#eq? @keyword "raw"))

; A member name after a dot remains an identifier even when its spelling
; also matches a contextual keyword in the surrounding flat token stream.
(source_file (delimiter ".") . (identifier) @property)
(source_file (delimiter ".") . (identifier) @function.method . (bracket "("))
(source_file (delimiter ".") . (identifier) @function.method . (operator "#") .
  [(bracket "(") (operator "<")])
