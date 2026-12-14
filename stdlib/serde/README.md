# serde

The serde package provides format-independent Serializer, Deserializer,
`Encode<T>`, `Decode<T>`, and `Codec<T>` interfaces. Use an explicit codec or
derive one for a record with a fixed field list and no custom initializer.

Import `serde` and add `#derive: serde` to the class. By default, `serde.encode`,
`serde.decode<T>`, `encodeToBytes` and `decodeFromBytes<T>` select
`DerivedCodec<T>`, which handles both supported primitives and derived records.
The format packages offer the same default: `json.marshal(raw record)`,
`json.unmarshal<Record>(text)`, `toml.encode(raw record)`,
`toml.decode<Record>(text)`, `cbor.marshal(raw record)` and
`cbor.unmarshal<Record>(bytes)`. Pass a final codec argument to any of these
functions to choose a different wire layout; there is no fallback if a codec
reports a failure or a format cannot represent a value.

The generated methods encode by field name and
decode in any field order. Required fields must appear once. A missing
optional field becomes null. Unknown fields produce an error. A field's
`#serde_name: "wire-name"` overrides its name in the encoded data and in
`serdeFieldName(index)`. `serdeFieldCount()` reports the number of fields.
Derivation supports primitive values, nested derived records, generic record
specializations and direct optional fields. Explicit codecs remain available
for custom layouts and construction rules.

Primitive codecs cover bool, signed and unsigned integer types, float types,
string and char. OptionalCodec<T>, SequenceCodec<T>, and StringMapCodec<T>
provide reusable composition. Sequence and map codecs use Vec-backed values.

DecodeLimits and DecodeBudget provide shared depth, element and byte counters.
DecodeBudget is an explicit helper; the current JSON and TOML DOM adapters do
not automatically apply it.

JSON and TOML provide DOM-backed Serializer and Deserializer adapters. The
`cbor` package provides binary Encoder and Decoder adapters. JSON
preserves raw numeric lexemes and supports f64 serialization and conversion.
TOML supports f64 conversion and has no null value or date-time codec.
ByteSerializer and ByteDeserializer are extension interfaces. With either
codec selection path, byte decoding loads the input, decodes the value and
checks `finish` before returning it. CBOR rejects trailing bytes and preserves
the limits of a caller-supplied Decoder.
The standard library acceptance suite exercises the JSON and TOML adapters.
