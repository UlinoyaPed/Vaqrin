module.exports = grammar({
  name: "vaqrin",
  extras: $ => [/\s/, $.line_comment, $.block_comment],
  word: $ => $.identifier,
  conflicts: $ => [[$.bracket, $.aggregate_fields], [$._atom, $.loop_label], [$._atom, $.loop_label, $.aggregate_field], [$.loop_label, $.keyword]],

  rules: {
    source_file: $ => repeat(choice(
      $.package_declaration, $.import_declaration, $.aggregate_fields, $.loop_label, $._token
    )),

    _atom: $ => choice(
      $.identifier, $.keyword, $.boolean, $.null_literal,
      $.attribute, $.number, $.string, $.interpolated_string, $.character
    ),
    _token: $ => choice($._atom, $.operator, $.delimiter, $.bracket),

    // The syntax compiler selects the type. For highlighting, a nonempty
    // identifier-colon list identifies fields without classifying bare {}.
    aggregate_fields: $ => prec.dynamic(1, seq("{", $.aggregate_field,
      repeat(seq(",", $.aggregate_field)), optional(","), "}")),
    loop_label: $ => prec.dynamic(2, seq(field("name", $.identifier),
      alias(":", $.delimiter), alias("for", $.keyword))),
    aggregate_field: $ => seq(field("name", $.identifier), ":",
      field("value", $.field_value)),
    field_value: $ => repeat1(choice($._atom, $.operator, alias(".", $.delimiter),
      $.aggregate_fields, $.field_group)),
    field_group: $ => choice(
      seq("(", repeat($._group_item), ")"),
      seq("[", repeat($._group_item), "]"),
      seq("{", repeat($._group_item), "}")
    ),
    _group_item: $ => choice($._atom, $.operator, $.delimiter, $.aggregate_fields, $.field_group, $.loop_label),

    package_declaration: $ => prec.right(seq("package", optional(field("name", $.identifier)))),
    import_declaration: $ => seq(
      "import", "(", $.import_item, repeat(seq(",", $.import_item)), optional(","), ")"
    ),
    import_item: $ => seq(
      field("path", $.import_path),
      optional(seq("as", field("alias", $.identifier)))
    ),
    import_path: $ => seq($.identifier, repeat(seq("/", $.identifier))),

    identifier: _ => /[_\p{XID_Start}][_\p{XID_Continue}]*/,
    keyword: _ => choice(
      "as", "pub", "var", "const", "comptime", "func", "method", "generator", "class",
      "interface", "enum", "error", "type", "static", "operator",
      "embed", "self", "extern", "export", "unsafe", "return", "yield", "break", "continue",
      "if", "else", "switch", "select", "for", "in", "move", "owned", "raw", "ref", "mut", "new", "orelse", "catch", "defer", "drop", "_"
    ),
    boolean: _ => choice("true", "false"),
    null_literal: _ => "null",
    attribute: _ => token(/#[_\p{XID_Start}][_\p{XID_Continue}]*/),
    number: _ => token(/(0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|[0-9][0-9_]*(\.[0-9][0-9_]*)?([eE][+-]?[0-9][0-9_]*)?)([iuf][0-9]+|[iu]size)?/),
    interpolated_string: $ => seq('f"', repeat(choice(
      $.interpolation_text, $.escape, $.escaped_brace, $.interpolation_field
    )), '"'),
    interpolation_text: _ => token.immediate(/[^"\\{}\r\n]+/),
    escaped_brace: _ => token.immediate(choice("{{", "}}")),
    interpolation_field: $ => seq("{", repeat1(choice(
      $._atom, $.operator, alias(".", $.delimiter), alias(",", $.delimiter),
      $.field_group, $.aggregate_fields
    )), optional($.format_specifier), "}"),
    format_specifier: _ => token(/:[^}"\r\n]*/),
    string: $ => seq('"', repeat(choice(/[^"\\\r\n]+/, $.escape)), '"'),
    character: $ => seq("'", choice(/[^'\\\r\n]/, $.escape), "'"),
    escape: _ => token(/\\(u\{[0-9a-fA-F]+\}|x[0-9a-fA-F]{2}|[^\r\n])/),
    line_comment: _ => token(seq("//", /[^\r\n]*/)),
    block_comment: _ => token(seq("/*", /[^*]*\*+([^/*][^*]*\*+)*/, "/")),
    operator: _ => choice(
      "<<%=", "<<|=", "<<=", ">>=", "+%=", "-%=", "*%=", "+|=", "-|=", "*|=",
      "<<%", "<<|", "..=", "=>", ":=", "<<", ">>", "..", "<=", ">=",
      "==", "!=", "&&", "||", "+=", "-=", "*=", "/=", "%=", "&=", "^=", "|=", "++",
      "--", "+%", "-%", "*%", "+|", "-|", "*|", "=", "+", "-", "*", "/", "%", "&",
      "^", "|", "~", "!", "?", "<", ">", "#"
    ),
    delimiter: _ => choice(".", ":", ";", ","),
    bracket: _ => choice("(", ")", "[", "]", "{", "}"),
  },
});
