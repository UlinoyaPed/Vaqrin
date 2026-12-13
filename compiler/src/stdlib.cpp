#include "compiler_internal.hpp"

#include <llvm/IR/IntrinsicsAArch64.h>
#include <llvm/IR/IntrinsicsARM.h>

namespace vqr::detail {

ValueAt Body::standardIntrinsic(std::string_view key, const Ast &n, const std::vector<Ast> &types) {
  if (key.starts_with("__vqr_atomic_")) return atomicIntrinsic(key.substr(13), n, types);
  if (key.starts_with("__vqr_bits_")) return bitIntrinsic(key.substr(11), n, types);
  if (key.starts_with("__vqr_thread_")) return threadIntrinsic(key.substr(13), n, types);
  if (key.starts_with("__vqr_task_")) return taskIntrinsic(key.substr(11), n, types);
  if (key.starts_with("__vqr_sync_")) return syncIntrinsic(key.substr(11), n);
  if (key == "__vqr_host_supports_tasks") return {p.boolTy, ir.getInt1(p.hostedLinux64())};
  if (key == "__vqr_host_supports_io") return {p.boolTy, ir.getInt1(p.hostedLinux64() || p.hostedMac64())};
  if (key == "__vqr_host_is_windows") return {p.boolTy, ir.getInt1(p.hostedWindows64())};
  if (key == "__vqr_clock_platform") {
    if (!p.hostedLinux64() && !p.hostedMac64() && !p.hostedWindows64())
      fail(n->span, "native clocks require hosted GNU/Linux, macOS or Windows MSVC on x86-64 or AArch64", "E290");
    return {p.integer(32, true), ir.getInt32(p.hostedWindows64() ? 2 : p.hostedMac64() ? 1 : 0)};
  }
  if (key == "__vqr_posix_would_block") return {p.integer(32, true), ir.getInt32(p.hostedMac64() ? 35 : 11)};
  if (key == "__vqr_default_heap") return {p.boolTy, ir.getInt1(p.heapAvailable())};
  if (key == "__vqr_validate_channel") {
    if (!p.hostedLinux64())
      fail(n->span, "channel requires hosted GNU/Linux x86-64 or AArch64", "E290");
    return voidValue();
  }
  auto arity = [&](unsigned count) {
    if (n->children.size() != count + 1) fail(n->span, "wrong intrinsic argument count");
  };
  if (key == "__vqr_commit_fields") {
    // Only accept the already materialized tuple and named mut formals.
    // Argument evaluation and initialization checks happened at the call
    // boundary. Ordinary assignment handles repeated slots and string drops.
    if (!types.empty() || n->children.size() < 3 || n->children[1]->kind != NodeKind::Name)
      fail(n->span, "field commit requires a tuple binding and writable targets", "E202");
    const auto &row = n->children[1];
    auto *layout = hint(row);
    if (!layout || layout->kind != Kind::Tuple || layout->parts.size() != n->children.size() - 2)
      fail(row->span, "field commit requires matching tuple arity", "E202");
    for (std::size_t i = 0; i < layout->parts.size(); ++i) {
      const auto &arg = n->children[i + 2];
      auto target = argumentExpression(arg);
      if (argumentMode(arg) != ParameterMode::Mut || target->kind != NodeKind::Name)
        fail(arg->span, "field commit requires a named mut argument", "E230");
      auto field = std::make_shared<Node>();
      field->kind = NodeKind::Member;
      field->text = std::to_string(i);
      field->span = row->span;
      field->children = {row};
      auto assign = std::make_shared<Node>();
      assign->kind = NodeKind::Assign;
      assign->text = "=";
      assign->span = arg->span;
      assign->children = {target, field};
      statement(assign);
    }
    return voidValue();
  }
  if (key == "__vqr_collect_results") {
    // Private standard-library expansion: (read<A>()!, read<B>()!, ...).
    // Keep the calls inside the ordinary tuple lowering so propagation
    // unwinds only the completed elements and runs enclosing defers.
    if (n->children.size() != 2 && n->children.size() != 3)
      fail(n->span, "result collection expects a producer and optional cursor", "E202");
    if (n->children.size() == 3 &&
        (argumentMode(n->children[2]) != ParameterMode::Mut ||
         argumentExpression(n->children[2])->kind != NodeKind::Name))
      fail(n->span, "result collection requires a named mutable cursor", "E230");
    auto producer = n->children[1];
    if (types.empty() || producer->kind != NodeKind::Name)
      fail(n->span, "result collection requires a producer and nonempty type list", "E202");
    auto node = [&](NodeKind kind, std::vector<Ast> children) {
      auto result = std::make_shared<Node>();
      result->kind = kind;
      result->span = n->span;
      result->children = std::move(children);
      return result;
    };
    auto tuple = node(NodeKind::Tuple, {});
    for (auto &type : types) {
      auto callee = node(NodeKind::Generic, {producer, type});
      auto call = node(NodeKind::Call, {callee});
      if (n->children.size() == 3) call->children.push_back(n->children[2]);
      auto item = node(NodeKind::Unary, {call});
      item->text = "post!";
      tuple->children.push_back(item);
    }
    return expression(tuple);
  }
  if (key == "__vqr_io_input_begin" || key == "__vqr_io_input_end" ||
      key == "__vqr_io_input_peek" || key == "__vqr_io_input_advance") {
    if (!unsafeDepth) fail(n->span, "raw input cursor operations require unsafe", "E240");
    // io and fmt share one runtime cursor without exporting its lock or
    // declaring the same foreign symbol in two independent packages.
    if (evaluating) fail(n->span, "host I/O is unavailable during compile-time evaluation", "E220");
    if (!p.hostedLinux64() && !p.hostedMac64())
      fail(n->span, "buffered standard input requires hosted Linux or macOS", "E290");
    if (!types.empty()) fail(n->span, "cursor operations do not take type arguments", "E202");
    if (key == "__vqr_io_input_peek") {
      arity(1);
      auto *code = p.integer(32, true);
      auto reason = expression(n->children[1], p.pointer(code, false));
      if (!live()) return neverValue();
      auto peek = p.module->getOrInsertFunction(std::string(key),
          FunctionType::get(code->ir, {ir.getPtrTy()}, false));
      return {code, ir.CreateCall(peek, {read(reason, n->span)})};
    }
    arity(0);
    auto action = p.module->getOrInsertFunction(std::string(key), FunctionType::get(ir.getVoidTy(), false));
    ir.CreateCall(action);
    return voidValue();
  }
  if (key == "__vqr_debug_enabled") {
    arity(0);
    return {p.boolTy, ir.getInt1(p.options.debug)};
  }
  if (key == "__vqr_debug_report_location") {
    arity(4);
    if (evaluating) fail(n->span, "host I/O is unavailable during compile-time evaluation", "E220");
    auto argument = [&](unsigned index, Type *type) -> Value * {
      auto value = expression(n->children[index], type);
      return live() ? read(value, n->span, false) : nullptr;
    };
    auto *file = argument(1, p.viewTy);
    if (!file) return neverValue();
    auto *line = argument(2, p.sizeTy);
    if (!line) return neverValue();
    auto *column = argument(3, p.sizeTy);
    if (!column) return neverValue();
    auto *function = argument(4, p.viewTy);
    if (!function) return neverValue();
    if (p.options.profile != "hosted") return voidValue();

    auto *ptr = ir.getPtrTy();
    auto *stream = p.standardStream(ir, true);
    auto *size = p.sizeTy->ir;
    auto write = p.module->getOrInsertFunction("fwrite", FunctionType::get(size, {ptr, size, size, ptr}, false));
    auto print = p.module->getOrInsertFunction("fprintf", FunctionType::get(ir.getInt32Ty(), {ptr, ptr}, true));
    auto emitText = [&](Value *view) {
      ir.CreateCall(write, {ir.CreateExtractValue(view, 0), ConstantInt::get(size, 1),
                            ir.CreateExtractValue(view, 1), stream});
    };
    emitText(file);
    ir.CreateCall(print, {stream, p.bytes(":%llu:%llu"),
                          ir.CreateZExtOrTrunc(line, ir.getInt64Ty()),
                          ir.CreateZExtOrTrunc(column, ir.getInt64Ty())});
    auto *named = block("panic.function"), *end = block("panic.message");
    ir.CreateCondBr(ir.CreateIsNotNull(ir.CreateExtractValue(function, 1)), named, end);
    ir.SetInsertPoint(named);
    ir.CreateCall(write, {p.bytes(" in "), ConstantInt::get(size, 1), ConstantInt::get(size, 4), stream});
    emitText(function);
    ir.CreateBr(end);
    ir.SetInsertPoint(end);
    ir.CreateCall(write, {p.bytes(": "), ConstantInt::get(size, 1), ConstantInt::get(size, 2), stream});
    return voidValue();
  }
  if (key == "__vqr_debug_breakpoint" || key == "__vqr_debug_trap") {
    arity(0);
    const bool fatal = key == "__vqr_debug_trap";
    ir.CreateCall(Intrinsic::getOrInsertDeclaration(p.module.get(), fatal ? Intrinsic::trap : Intrinsic::debugtrap));
    if (!fatal) return voidValue();
    ir.CreateUnreachable();
    return neverValue();
  }
  if (key == "__vqr_windows_system_entropy" || key == "__vqr_windows_fill_entropy") {
    const bool available = p.hostedWindows64();
    if (key == "__vqr_windows_system_entropy") {
      arity(0);
      return {p.boolTy, ir.getInt1(available)};
    }
    arity(2);
    if (!available)
      fail(n->span, "Windows system entropy requires hosted MSVC x86-64 or AArch64", "E290");
    auto *bytePointer = p.pointer(p.integer(8, false), false);
    auto destination = expression(n->children[1], bytePointer);
    if (!live()) return neverValue();
    auto *buffer = read(destination, n->span);
    auto length = expression(n->children[2], p.integer(32, false));
    if (!live()) return neverValue();
    auto *i32 = ir.getInt32Ty();
    auto *ptr = ir.getPtrTy();
    auto *signature = FunctionType::get(i32, {ptr, ptr, i32, i32}, false);
    auto provider = p.module->getOrInsertFunction("BCryptGenRandom", signature);
    cast<Function>(provider.getCallee())->addFnAttr("vaqrin.bcrypt");
    // The system-preferred provider requires a null algorithm handle.
    constexpr unsigned useSystemPreferredRng = 2;
    auto *status = ir.CreateCall(provider, {ConstantPointerNull::get(ptr), buffer, read(length, n->span),
                                          ir.getInt32(useSystemPreferredRng)});
    return {p.integer(32, true), status};
  }
  if (key == "__vqr_decimal_width") {
    arity(0);
    if (types.size() != 1) fail(n->span, "floating-point parsing requires one target type");
    auto *target = parseType(types[0]);
    if (target->kind != Kind::Float) fail(n->span, "floating-point parsing requires f32 or f64");
    return {p.integer(32, true), ir.getInt32(target->bits)};
  }
  // The calling library derives the pointer from the receiver's owned
  // backing storage. This carries static provenance, not a reference or loan.
  if (key == "__vqr_owned_element_address") {
    arity(1);
    const int self = findLocal("self");
    const bool supported = lexicalFile().package == "coll" || lexicalFile().package == "linalg" ||
                           lexicalFile().package == "json" || lexicalFile().package == "toml";
    if (!unsafeDepth || !lexicalFile().standard || !supported || self < 0 ||
        locals[self].addressParameter != 0)
      fail(n->span, "owned element address requires a standard-library receiver", "E240");
    auto pointer = expression(n->children[1]);
    if (!live()) return neverValue();
    if (pointer.type->kind != Kind::Pointer)
      fail(n->span, "owned element address requires a raw pointer", "E230");
    if (!pointer.type->readOnly && locals[self].type->readOnly)
      fail(n->span, "read-only receiver cannot expose writable owned storage", "E230");
    Borrow origin{self, -1, true};
    // An element is a subposition, not the receiver slot itself.
    origin.fields.push_back(std::numeric_limits<unsigned>::max());
    trackSubposition(origin);
    return {pointer.type, read(pointer, n->span), nullptr, false, -1, false,
            pointer.temporaryBorrow, std::move(origin)};
  }
  if (key == "__vqr_borrow_from_self") {
    arity(1);
    int self = findLocal("self");
    if (!unsafeDepth || !lexicalFile().standard || self < 0 || self != returnRoot ||
        (lexicalFile().package != "coll" && lexicalFile().package != "cell" && lexicalFile().package != "sync"))
      fail(n->span, "storage borrow requires an unsafe standard-library receiver contract", "E240");
    auto address = expression(n->children[1]);
    if (!live()) return neverValue();
    if (address.type->kind != Kind::Pointer) fail(n->span, "storage borrow requires a raw pointer");
    if (!address.type->readOnly && locals[self].type->readOnly)
      fail(n->span, "const receiver cannot return a mutable reference", "E230");
    return {p.reference(address.type->parts[0], address.type->readOnly),
            read(address, n->span),
            nullptr,
            false,
            -1,
            false,
            address.temporaryBorrow,
            {self, -1}};
  }
  if (key == "__vqr_encode_system_error" || key == "__vqr_decode_system_error") {
    arity(1);
    constexpr std::uint32_t systemMask = 0xc0000000u, systemTag = 0x40000000u;
    auto *i32 = p.integer(32, true);
    bool encode = key == "__vqr_encode_system_error";
    auto value = expression(n->children[1], encode ? i32 : p.errorTy);
    if (!live()) return neverValue();
    auto *raw = read(value, n->span);
    if (encode) return {p.errorTy, ir.CreateOr(raw, ir.getInt32(systemTag))};
    auto *status = ir.CreateAnd(raw, ir.getInt32(~systemMask));
    auto *present = ir.CreateICmpEQ(ir.CreateAnd(raw, ir.getInt32(systemMask)), ir.getInt32(systemTag));
    auto *type = p.aggregate(Kind::Optional, {i32});
    return {type, ir.CreateSelect(present, wrap(type, status, true).value, Constant::getNullValue(type->ir))};
  }
  if (key == "__vqr_unaligned_load" || key == "__vqr_unaligned_store") {
    bool store = key == "__vqr_unaligned_store";
    arity(store ? 2 : 1);
    if (!unsafeDepth) fail(n->span, "unaligned access requires unsafe", "E240");
    auto reference = expression(n->children[1]);
    if (!live()) return neverValue();
    if (reference.type->kind != Kind::Pointer || (store && reference.type->readOnly))
      fail(n->span, "unaligned access requires a suitably qualified pointer");
    auto *element = reference.type->parts[0];
    if (element->kind != Kind::Int && element->kind != Kind::Float && element->kind != Kind::Bool)
      fail(n->span, "unaligned access requires scalar lanes");
    auto *address = read(reference, n->span);
    if (!store) return {element, ir.CreateAlignedLoad(element->ir, address, Align(1))};
    auto value = expression(n->children[2], element);
    if (!live()) return neverValue();
    ir.CreateAlignedStore(read(value, n->span), address, Align(1));
    return voidValue();
  }
  if (key == "__vqr_pointer_address") {
    arity(1);
    auto pointer = expression(n->children[1]);
    if (!live()) return neverValue();
    if (pointer.type->kind != Kind::Pointer || !pointer.type->ir->isPointerTy())
      fail(n->span, "address conversion requires an ordinary pointer");
    return {p.sizeTy, ir.CreatePtrToInt(read(pointer, n->span), p.sizeTy->ir)};
  }
  if (key == "__vqr_mmio_load" || key == "__vqr_mmio_store" || key == "__vqr_mmio_pointer") {
    auto operation = key == "__vqr_mmio_load" ? "volatileLoad" :
                     key == "__vqr_mmio_store" ? "volatileStore" : "ptrFromInt";
    return builtin(operation, n, types, nullptr);
  }
  if (key == "__vqr_mmio_compiler_barrier" || key == "__vqr_mmio_memory_barrier") {
    arity(0);
    ir.CreateFence(AtomicOrdering::SequentiallyConsistent,
                   key == "__vqr_mmio_compiler_barrier" ? SyncScope::SingleThread : SyncScope::System);
    return voidValue();
  }
  if (key == "__vqr_mmio_instruction_barrier") {
    arity(0);
    auto target = p.targetTriple();
    if (!target.isARM() && !target.isThumb() && !target.isAArch64())
      fail(n->span, "instruction barriers are supported on ARM targets", "E290");
    Intrinsic::ID id = target.isAArch64() ? static_cast<Intrinsic::ID>(Intrinsic::aarch64_isb)
                                         : static_cast<Intrinsic::ID>(Intrinsic::arm_isb);
    ir.CreateCall(Intrinsic::getOrInsertDeclaration(p.module.get(), id), {ir.getInt32(15)});
    return voidValue();
  }
  if (key.starts_with("__vqr_convert_")) {
    auto op = key.substr(14);
    if (op == "float") {
      arity(1);
      if (types.size() != 1) fail(n->span, "toFloat requires one target type");
      auto *to = parseType(types[0]);
      if (to->kind != Kind::Float) fail(n->span, "toFloat requires a floating-point type");
      return castNumber(to, n->children[1], n->span);
    }
    if (op == "trunc") return builtin("truncToInt", n, types, nullptr);
    if (op == "trunc_bits") {
      arity(1);
      if (types.size() != 1) fail(n->span, "truncBits requires one target type");
      auto *target = parseType(types[0]);
      auto value = expression(n->children[1]);
      if (!live()) return neverValue();
      if (target->kind != Kind::Int || value.type->kind != Kind::Int || target->bits >= value.type->bits)
        fail(n->span, "truncBits requires an integer destination narrower than its integer source", "E201");
      return {target, ir.CreateTrunc(read(value, n->span), target->ir)};
    }
    if (op == "floor") return builtin("floorToInt", n, types, nullptr);
    if (op == "ceil") return builtin("ceilToInt", n, types, nullptr);
    if (op == "round") return builtin("roundToInt", n, types, nullptr);
    if (op == "bit_cast") return builtin("bitCast", n, types, nullptr);
    fail(n->span, "unknown conversion operation");
  }
  if (key.starts_with("__vqr_parse_")) {
    auto operation = key.substr(12);
    if (types.size() != 1) fail(n->span, "integer parsing requires one target type");
    auto *target = parseType(types[0]);
    if (target->kind != Kind::Int || target->bits > 128)
      fail(n->span, "integer parsing requires an integer type of at most 128 bits");
    if (operation == "signed") {
      arity(0);
      return {p.boolTy, ir.getInt1(target->sign)};
    }
    auto *wide = p.integer(128, false);
    if (operation == "bits") {
      arity(1);
      auto bits = expression(n->children[1], wide);
      if (!live()) return neverValue();
      return {target, ir.CreateTruncOrBitCast(read(bits, n->span), target->ir)};
    }
    if (operation == "quotient" || operation == "remainder" || operation == "scale") {
      arity(2);
      auto *word = IntegerType::get(ir.getContext(), target->bits <= 32 ? 32 : target->bits <= 64 ? 64 : 128);
      auto value = expression(n->children[1], wide);
      if (!live()) return neverValue();
      auto *amount = ir.CreateTruncOrBitCast(read(value, n->span), word);
      auto radix = expression(n->children[2], p.integer(8, false));
      if (!live()) return neverValue();
      auto *base = ir.CreateZExt(read(radix, n->span), word);
      auto *out = operation == "quotient" ? ir.CreateUDiv(amount, base) :
                  operation == "remainder" ? ir.CreateURem(amount, base) : ir.CreateMul(amount, base);
      return {wide, ir.CreateZExtOrBitCast(out, wide->ir)};
    }
    if (operation != "limit") fail(n->span, "unknown integer parsing operation");
    arity(1);
    auto negative = expression(n->children[1], p.boolTy);
    if (!live()) return neverValue();
    APInt max = target->sign ? APInt::getSignedMaxValue(target->bits) : APInt::getMaxValue(target->bits);
    auto *positiveLimit = ConstantInt::get(ir.getContext(), max.zextOrTrunc(128));
    if (!target->sign) return {wide, positiveLimit};
    auto *negativeLimit = ConstantInt::get(ir.getContext(), APInt::getSignedMinValue(target->bits).zextOrTrunc(128));
    return {wide, ir.CreateSelect(read(negative, n->span), negativeLimit, positiveLimit)};
  }
  if (key == "__vqr_text_borrow_utf8") {
    arity(1);
    if (!unsafeDepth) fail(n->span, "borrowing validated UTF-8 requires unsafe", "E240");
    auto data = expression(n->children[1], p.slice(p.integer(8, false), true));
    if (!live()) return neverValue();
    auto *slice = read(data, n->span);
    auto *view = ir.CreateInsertValue(UndefValue::get(p.viewTy->ir), ir.CreateExtractValue(slice, 0), 0);
    return trackView({p.viewTy, ir.CreateInsertValue(view, ir.CreateExtractValue(slice, 1), 1),
                      nullptr, false, -1, false, data.temporaryBorrow, data.origin}, n->span);
  }
  if (key == "__vqr_char_code") {
    arity(1);
    auto value = expression(n->children[1], p.charTy);
    if (!live()) return neverValue();
    return {p.integer(32, false), read(value, n->span)};
  }
  if (key == "__vqr_optional_present" || key == "__vqr_result_ok" || key == "__vqr_result_error") {
    arity(1);
    auto wrapper = expression(n->children[1]);
    if (!live()) return neverValue();
    auto kind = key == "__vqr_optional_present" ? Kind::Optional : Kind::Result;
    if (wrapper.type->kind == Kind::Reference) wrapper = dereference(wrapper, n->span);
    if (wrapper.type->kind != kind || !wrapper.address)
      fail(n->span, "tag inspection requires a place of the matching wrapper type");
    requireInit(wrapper, n->span);
    checkAccess(wrapper, false, n->span);
    auto *tag = ir.CreateStructGEP(wrapper.type->ir, wrapper.address, 0);
    if (kind == Kind::Optional) return {p.boolTy, ir.CreateLoad(ir.getInt1Ty(), tag)};
    auto *error = ir.CreateLoad(ir.getInt32Ty(), tag);
    auto *ok = ir.CreateIsNull(error);
    if (key == "__vqr_result_ok") return {p.boolTy, ok};
    auto *type = p.aggregate(Kind::Optional, {p.errorTy});
    return {type, ir.CreateSelect(ok, Constant::getNullValue(type->ir), wrap(type, error, true).value)};
  }
  if (key == "__vqr_unreachable") {
    arity(0);
    if (!unsafeDepth) fail(n->span, "unreachableUnchecked requires unsafe", "E240");
    ir.CreateUnreachable();
    return neverValue();
  }
  if (key == "__vqr_optional_pointer" || key == "__vqr_result_pointer") {
    arity(1);
    auto pointer = expression(n->children[1]);
    if (!live()) return neverValue();
    bool optional = key == "__vqr_optional_pointer";
    if (pointer.type->kind != Kind::Pointer ||
        pointer.type->parts[0]->kind != (optional ? Kind::Optional : Kind::Result))
      fail(n->span, "payload access requires a pointer to the matching wrapper type");
    auto *wrapper = pointer.type->parts[0];
    auto *element = p.pointer(wrapper->parts[0], pointer.type->readOnly);
    auto *type = p.aggregate(Kind::Optional, {element});
    ValueAt place{wrapper, nullptr, read(pointer, n->span), !pointer.type->readOnly, -1,
                  true, pointer.temporaryBorrow, storedBorrow(pointer)};
    checkAccess(place, false, n->span);
    auto *tag = ir.CreateLoad(optional ? ir.getInt1Ty() : ir.getInt32Ty(),
                              ir.CreateStructGEP(wrapper->ir, place.address, 0));
    auto *valid = optional ? tag : ir.CreateIsNull(tag);
    auto *payload = ir.CreateStructGEP(wrapper->ir, place.address, 1);
    if (place.origin.raw && place.origin.canProjectFields && !place.origin.alternatives) {
      place.origin.fields.push_back(1);
      trackSubposition(place.origin);
    }
    return {type, ir.CreateSelect(valid, wrap(type, payload, true).value, Constant::getNullValue(type->ir)),
            nullptr, false, -1, false, place.temporaryBorrow, std::move(place.origin)};
  }
  if (key == "__vqr_char") {
    arity(1);
    auto scalar = expression(n->children[1], p.integer(32, false));
    if (!live()) return neverValue();
    auto *raw = read(scalar, n->span);
    auto *surrogate =
        ir.CreateAnd(ir.CreateICmpUGE(raw, ir.getInt32(0xd800)), ir.CreateICmpULE(raw, ir.getInt32(0xdfff)));
    guard(ir, ir.CreateAnd(ir.CreateICmpULE(raw, ir.getInt32(0x10ffff)), ir.CreateNot(surrogate)));
    return {p.charTy, raw};
  }
  if (key == "__vqr_total_less") {
    arity(2);
    auto left = expression(n->children[1]);
    if (!live()) return neverValue();
    auto *a = read(left, n->span, false);
    auto right = expression(n->children[2], left.type);
    if (!live()) return neverValue();
    auto *b = read(right, n->span, false);
    if (left.type->kind == Kind::Int)
      return {p.boolTy, binaryNumber(ir, "<", a, b, left.type->sign, left.type->sign)};
    if (left.type->kind != Kind::Float) fail(n->span, "total ordering requires numbers");
    auto *bits = ir.getIntNTy(left.type->bits);
    auto *sign = ConstantInt::get(bits, APInt::getSignMask(left.type->bits));
    auto order = [&](Value *value) {
      auto *raw = ir.CreateBitCast(value, bits);
      auto *negative = ir.CreateICmpSLT(raw, ConstantInt::get(bits, 0));
      return ir.CreateSelect(negative, ir.CreateNot(raw), ir.CreateXor(raw, sign));
    };
    return {p.boolTy, ir.CreateICmpULT(order(a), order(b))};
  }
  if (key == "__vqr_alloc_bytes") {
    arity(2);
    if (!p.heapAvailable()) fail(n->span, "this target has no default byte allocator", "E290");
    auto size = expression(n->children[1], p.sizeTy);
    if (!live()) return neverValue();
    auto *bytes = read(size, n->span);
    auto alignment = expression(n->children[2], p.sizeTy);
    if (!live()) return neverValue();
    auto *natural = read(alignment, n->span);
    auto *word = ConstantInt::get(p.sizeTy->ir, p.pointerBits() / 8);
    auto *align = ir.CreateSelect(ir.CreateICmpULT(natural, word), word, natural);
    auto *mask = ir.CreateSub(align, ConstantInt::get(p.sizeTy->ir, 1));
    auto *total = ir.CreateAdd(bytes, mask);
    auto *allocate = block("allocation.bytes"), *end = block("allocation.done");
    auto *start = ir.GetInsertBlock();
    auto *pointer = p.pointer(p.integer(8, false), false);
    auto *optional = p.aggregate(Kind::Optional, {pointer});
    auto *result = p.aggregate(Kind::Result, {optional});
    auto failure = wrap(result, ir.getInt32(0xfffffffc), false);
    ir.CreateCondBr(ir.CreateICmpUGE(total, bytes), allocate, end);
    ir.SetInsertPoint(allocate);
    auto *padded = ir.CreateAnd(total, ir.CreateNot(mask));
    auto *address = allocateAligned(align, padded);
    auto success = wrap(result, wrap(optional, address, true).value, true);
    auto *value = ir.CreateSelect(ir.CreateIsNotNull(address), success.value, failure.value);
    ir.CreateBr(end);
    ir.SetInsertPoint(end);
    auto *out = ir.CreatePHI(result->ir, 2);
    out->addIncoming(value, allocate);
    out->addIncoming(failure.value, start);
    return {result, out};
  }
  if (key == "__vqr_zeroed_byte_array") {
    arity(0);
    if (types.size() != 1) fail(n->span, "zeroed storage requires a byte array type");
    auto *array = parseType(types[0]);
    if (array->kind != Kind::Array || array->parts[0] != p.integer(8, false))
      fail(n->span, "zeroed storage requires a byte array type");
    return {array, Constant::getNullValue(array->ir)};
  }
  if (key == "__vqr_uninitialized") {
    arity(0);
    if (types.size() != 1) fail(n->span, "uninitialized storage requires an element type");
    auto *raw = p.rawStorage(parseType(types[0]), n->span);
    return {raw, UndefValue::get(raw->ir)};
  }
  if (key == "__vqr_raw_address") {
    arity(1);
    auto value = expression(n->children[1]);
    if (!live()) return neverValue();
    if (value.type->kind != Kind::Pointer || value.type->parts[0]->kind != Kind::RawStorage)
      fail(n->span, "expected a pointer to raw storage");
    auto *raw = value.type->parts[0];
    auto *pointer = p.pointer(raw->parts[0], value.type->readOnly);
    return {pointer, ir.CreateStructGEP(raw->ir, read(value, n->span), 0)};
  }
  if (key == "__vqr_little_endian") {
    arity(0);
    return {p.boolTy, ir.getInt1(p.module->getDataLayout().isLittleEndian())};
  }
  if (key == "__vqr_move_bytes") {
    arity(3);
    auto *byte = p.integer(8, false);
    auto destination = expression(n->children[1], p.pointer(byte, false));
    if (!live()) return neverValue();
    auto *output = read(destination, n->span);
    auto source = expression(n->children[2], p.pointer(byte, true));
    if (!live()) return neverValue();
    auto *input = read(source, n->span);
    auto count = expression(n->children[3], p.sizeTy);
    if (!live()) return neverValue();
    ir.CreateMemMove(output, Align(1), input, Align(1), read(count, n->span));
    return voidValue();
  }
  if (key == "__vqr_serde_value_kind" || key == "__vqr_input_value_kind") {
    arity(0);
    if (types.size() != 1) fail(n->span, "value classification requires one type");
    auto *type = parseType(types[0]);
    unsigned code = 0;
    if (type == p.boolTy) code = 1;
    else if (type == p.textTy) code = 2;
    else if (type->kind == Kind::Int) code = type->sign ? 3 : 4;
    else if (type->kind == Kind::Float) code = 5;
    else if (type->kind == Kind::Char) code = 6;
    if (!code && key == "__vqr_input_value_kind")
      fail(n->span, "typed input requires an integer, float, bool, char or owning string", "E230");
    return {p.integer(8, false), ir.getInt8(code)};
  }
  if (key == "__vqr_has_interface") {
    arity(0);
    if (types.size() != 2) fail(n->span, "hasInterface requires a type and an interface");
    auto *type = parseType(types[0]);
    auto *interface = parseType(types[1]);
    if (interface->kind != Kind::Interface) fail(n->span, "hasInterface requires an interface argument");
    p.ensureSized(type, n->span);
    return {p.boolTy, ir.getInt1(type->conformances.contains(interface))};
  }
  if (key == "__vqr_c_field_count" || key == "__vqr_c_field_offset") {
    const bool offset = key == "__vqr_c_field_offset";
    arity(offset ? 1 : 0);
    if (types.size() != 1) fail(n->span, "C layout requires one type argument", "E290");
    auto *type = parseType(types[0]);
    if (!p.hasCLayout(type, n->span))
      fail(n->span, "C layout requires a supported C scalar, array or trivial #repr: C aggregate", "E290");
    if (!offset) return {p.sizeTy, ConstantInt::get(p.sizeTy->ir, type->fields.size())};
    auto index = expression(n->children[1], p.sizeTy);
    auto *number = dyn_cast<ConstantInt>(read(index, n->span));
    if (!number || number->getZExtValue() >= type->fields.size())
      fail(n->span, "C field index is outside the aggregate", "E290");
    auto *layout = p.module->getDataLayout().getStructLayout(cast<StructType>(type->ir));
    auto field = type->fields[number->getZExtValue()].index;
    return {p.sizeTy, ConstantInt::get(p.sizeTy->ir, layout->getElementOffset(field))};
  }
  if (key == "__vqr_type_name" || key == "__vqr_alloc_size" || key == "__vqr_alignment" ||
      key == "__vqr_bit_width" || key == "__vqr_copyable" || key == "__vqr_movable" ||
      key == "__vqr_trivial_drop" || key == "__vqr_is_float" || key == "__vqr_sendable" || key == "__vqr_shareable") {
    arity(0);
    if (types.size() != 1) fail(n->span, "metadata requires one type argument");
    auto *type = parseType(types[0]);
    p.ensureSized(type, n->span);
    if (key == "__vqr_type_name") {
      SmallVector<Constant *> fields{p.bytes(type->name), ConstantInt::get(p.sizeTy->ir, type->name.size())};
      return {p.viewTy, ConstantStruct::get(cast<StructType>(p.viewTy->ir), fields)};
    }
    if (key == "__vqr_is_float") return {p.boolTy, ir.getInt1(type->kind == Kind::Float)};
    if (key == "__vqr_copyable") return {p.boolTy, ir.getInt1(p.copyable(type))};
    if (key == "__vqr_movable") return {p.boolTy, ir.getInt1(p.movable(type))};
    if (key == "__vqr_trivial_drop") return {p.boolTy, ir.getInt1(!p.drops(type))};
    if (key == "__vqr_sendable" || key == "__vqr_shareable")
      return {p.boolTy, ir.getInt1(p.transferable(type, key == "__vqr_shareable"))};
    const auto &layout = p.module->getDataLayout();
    auto *storage = p.storage(type);
    auto count = layout.getTypeAllocSize(storage).getFixedValue();
    if (key == "__vqr_alignment") count = layout.getABITypeAlign(storage).value();
    if (key == "__vqr_bit_width") count = layout.getTypeSizeInBits(storage).getFixedValue();
    return {p.sizeTy, ConstantInt::get(p.sizeTy->ir, count)};
  }
  if (!unsafeDepth) fail(n->span, "raw storage intrinsic requires an unsafe block", "E240");
  if (key == "__vqr_text_from_utf8") {
    arity(1);
    if (!p.heapAvailable()) fail(n->span, "this target has no allocator for owning text", "E290");
    auto data = expression(n->children[1], p.slice(p.integer(8, false), true));
    if (!live()) return neverValue();
    auto *source = read(data, n->span);
    auto *length = ir.CreateExtractValue(source, 1);
    auto *sizeTy = p.sizeTy->ir;
    const auto &layout = p.module->getDataLayout();
    auto headerSize = layout.getTypeAllocSize(sizeTy).getFixedValue();
    auto size = [&](std::uint64_t n) { return ConstantInt::get(sizeTy, n); };
    auto *ptr = PointerType::getUnqual(p.context);
    auto *result = p.aggregate(Kind::Result, {p.textTy});
    auto failed = wrap(result, ir.getInt32(0xfffffffc), false);
    auto *start = ir.GetInsertBlock(), *allocate = block("text.allocate"), *copy = block("text.copy"),
         *end = block("text.end");
    auto limit = (std::uint64_t{1} << (p.pointerBits() - 1)) - headerSize;
    ir.CreateCondBr(ir.CreateICmpULT(length, size(limit)), allocate, end);
    ir.SetInsertPoint(allocate);
    auto malloc = p.module->getOrInsertFunction("malloc", FunctionType::get(ptr, {sizeTy}, false));
    auto *owner = ir.CreateCall(malloc, {ir.CreateAdd(size(headerSize), length)});
    ir.CreateCondBr(ir.CreateIsNotNull(owner), copy, end);
    ir.SetInsertPoint(copy);
    ir.CreateStore(size(1), owner);
    auto *bytes = ir.CreateConstGEP1_64(ir.getInt8Ty(), owner, headerSize);
    // Empty slices are allowed to have a null data pointer.
    auto *input = ir.CreateExtractValue(source, 0);
    input = ir.CreateSelect(ir.CreateICmpEQ(length, size(0)), bytes, input);
    ir.CreateMemCpy(bytes, Align(1), input, Align(1), length);
    auto *value = ir.CreateInsertValue(Constant::getNullValue(p.textTy->ir), bytes, 0);
    value = ir.CreateInsertValue(value, length, 1);
    value = ir.CreateInsertValue(value, owner, 2);
    auto ready = wrap(result, value, true);
    ir.CreateBr(end);
    ir.SetInsertPoint(end);
    auto *phi = ir.CreatePHI(result->ir, 3);
    phi->addIncoming(failed.value, start);
    phi->addIncoming(failed.value, allocate);
    phi->addIncoming(ready.value, copy);
    return {result, phi};
  }
  if (types.size() != 1) fail(n->span, "raw storage intrinsic requires an element type");
  auto *element = parseType(types[0]);
  p.ensureSized(element, n->span);
  auto *ptr = p.pointer(element, false);
  const auto &layout = p.module->getDataLayout();
  auto *sizeType = p.sizeTy->ir;
  auto size = [&](std::uint64_t value) { return ConstantInt::get(sizeType, value); };
  bool heap = p.heapAvailable();
  if (key == "__vqr_alloc") {
    arity(1);
    if (!heap) fail(n->span, "this target has no allocator for growing collections", "E290");
    auto count = expression(n->children[1], p.sizeTy);
    if (!live()) return neverValue();
    auto *length = read(count, n->span);
    auto align =
        std::max<std::uint64_t>(p.pointerBits() / 8, layout.getABITypeAlign(p.storage(element)).value());
    auto stride = layout.getTypeAllocSize(p.storage(element)).getFixedValue();
    auto limit = (std::uint64_t{1} << (p.pointerBits() - 1)) - align;
    auto *valid = stride ? ir.CreateICmpULE(length, size(limit / stride)) : ir.getTrue();
    auto *from = ir.GetInsertBlock();
    auto *allocate = block("buffer.allocate"), *end = block("buffer.end");
    ir.CreateCondBr(valid, allocate, end);
    ir.SetInsertPoint(allocate);
    auto *bytes = ir.CreateMul(length, size(stride));
    auto *padded = ir.CreateAnd(ir.CreateAdd(bytes, size(align - 1)), size(~(align - 1)));
    padded = ir.CreateSelect(ir.CreateICmpEQ(padded, size(0)), size(align), padded);
    auto *address = allocateAligned(size(align), padded);
    auto *result = p.aggregate(Kind::Result, {ptr});
    auto failed = wrap(result, ir.getInt32(0xfffffffc), false);
    auto *out = ir.CreateSelect(ir.CreateIsNotNull(address), wrap(result, address, true).value, failed.value);
    ir.CreateBr(end);
    ir.SetInsertPoint(end);
    auto *phi = ir.CreatePHI(result->ir, 2);
    phi->addIncoming(failed.value, from);
    phi->addIncoming(out, allocate);
    return {result, phi};
  }
  if (key == "__vqr_slice" || key == "__vqr_const_slice" ||
      key == "__vqr_owned_const_slice") {
    arity(2);
    const bool owned = key == "__vqr_owned_const_slice";
    auto *slice = p.slice(element, key != "__vqr_slice");
    Borrow origin;
    if (owned) {
      const int self = findLocal("self");
      if (!unsafeDepth || !lexicalFile().standard || lexicalFile().package != "coll" ||
          self < 0 || locals[self].addressParameter != 0)
        fail(n->span, "owned storage slice requires a standard-library receiver", "E240");
      origin = Borrow{self, -1, true};
      origin.fields.push_back(std::numeric_limits<unsigned>::max());
      trackSubposition(origin);
      origin.canProjectFields = false;
    }
    auto data = expression(n->children[1], p.aggregate(Kind::Optional, {ptr}));
    if (!live()) return neverValue();
    auto *raw = read(data, n->span);
    auto length = expression(n->children[2], p.sizeTy);
    if (!live()) return neverValue();
    auto *base = ir.CreateInsertValue(Constant::getNullValue(slice->ir), ir.CreateExtractValue(raw, 1), 0);
    auto *descriptor = ir.CreateInsertValue(base, read(length, n->span), 1);
    if (!owned) return {slice, descriptor};
    return {slice, descriptor, nullptr, false, -1, false,
            data.temporaryBorrow || length.temporaryBorrow, std::move(origin)};
  }
  if (key == "__vqr_slot_swap" || key == "__vqr_slot_replace") {
    if (!lexicalFile().standard || lexicalFile().package != "core")
      fail(n->span, "slot exchange is an internal core intrinsic", "E240");
    arity(2);
    if (!p.movable(element)) fail(n->span, "slot exchange requires a Movable element", "E230");
    auto left = expression(n->children[1], ptr);
    if (!live()) return neverValue();
    auto *a = read(left, n->span);
    auto *type = p.storage(element);
    if (key == "__vqr_slot_replace") {
      // The wrapper already owns the replacement. Relocate its value parameter
      // directly rather than copying it or depending on a source-level move.
      const auto &source = n->children[2];
      const int id = source->kind == NodeKind::Name ? findLocal(source->text) : -1;
      if (id < 0 || locals[id].type != element)
        fail(source->span, "slot replacement requires a local owner of the element type", "E230");
      auto next = takeOwnedLocal(id, name(source), source->span);
      rejectViewEscape(next, n->span);
      auto *replacement = read(next, n->span);
      auto *previous = ir.CreateLoad(type, a);
      ir.CreateStore(replacement, a);
      return {element, previous};
    }
    auto right = expression(n->children[2], ptr);
    if (!live()) return neverValue();
    auto *b = read(right, n->span);
    if (a == b || layout.getTypeAllocSize(type).isZero()) return voidValue();
    auto *relocate = block("slot.swap"), *done = block("slot.swap.done");
    ir.CreateCondBr(ir.CreateICmpEQ(a, b), done, relocate);
    ir.SetInsertPoint(relocate);
    auto *first = ir.CreateLoad(type, a);
    auto *second = ir.CreateLoad(type, b);
    ir.CreateStore(second, a);
    ir.CreateStore(first, b);
    ir.CreateBr(done);
    ir.SetInsertPoint(done);
    return voidValue();
  }
  if (key != "__vqr_free" && key != "__vqr_slot_take" && key != "__vqr_slot_write" &&
      key != "__vqr_slot_drop")
    fail(n->span, "unknown standard-library intrinsic");
  arity(key == "__vqr_slot_write" ? 2 : 1);
  auto data = expression(n->children[1], ptr);
  if (!live()) return neverValue();
  auto *address = read(data, n->span);
  if (key == "__vqr_free") {
    // A freestanding empty Vec can be destroyed without linking an allocator.
    if (heap)
      freeAllocation(address, true);
    else
      guard(ir, ir.getFalse());
  } else if (key == "__vqr_slot_take") {
    if (!p.movable(element)) fail(n->span, "buffer element cannot be moved");
    const auto &origin = data.origin;
    // A direct address of an owning local has compiler-managed cleanup.
    // Relocating from it must also end that slot's initialized lifetime.
    if (origin.root >= 0 && origin.canProjectFields && origin.fields.empty() &&
        !origin.alternatives && !origin.captures && !origin.independentHeap) {
      const int id = origin.root;
      const auto &source = locals[id];
      if (source.slot == address && source.type == element && !source.refCapture) {
        requireSubposition(origin, n->span);
        return takeOwnedLocal(id, {element, nullptr, address, source.writable, id, true,
                                   false, source.origin}, n->span);
      }
    }
    return {element, ir.CreateLoad(p.storage(element), address)};
  } else if (key == "__vqr_slot_drop") {
    drop(element, address);
  } else {
    auto value = expression(n->children[2], element);
    if (!live()) return neverValue();
    rejectViewEscape(value, n->span);
    ir.CreateStore(read(value, n->span), address);
  }
  return voidValue();
}

} // namespace vqr::detail
