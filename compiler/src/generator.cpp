#include "compiler_internal.hpp"

#include <llvm/Analysis/ValueTracking.h>
#include <llvm/IR/CFG.h>
#include <llvm/IR/Dominators.h>
#include <llvm/Transforms/Utils/Local.h>

#include <limits>

namespace vqr::detail {
namespace {

// A still-opaque slot can remain on the ordinary call stack if every path
// entering an existing continuation writes the whole slot before using it.
bool crossesSuspension(AllocaInst *slot, ArrayRef<BasicBlock *> continuations) {
  SmallVector<BasicBlock *> pending(continuations.begin(), continuations.end());
  SmallPtrSet<BasicBlock *, 16> seen;
  while (!pending.empty()) {
    auto *block = pending.pop_back_val();
    if (!seen.insert(block).second) continue;
    bool overwritten = false;
    for (auto &instruction : *block) {
      if (auto *store = dyn_cast<StoreInst>(&instruction); store && store->getPointerOperand() == slot) {
        overwritten = true;
        break;
      }
      if (llvm::is_contained(instruction.operands(), slot)) return true;
    }
    if (!overwritten)
      llvm::append_range(pending, successors(block));
  }
  return false;
}

void spillAddress(Instruction *pointer, Value *frame, BasicBlock::iterator allocaPoint, Span span) {
  SmallVector<const Value *> roots;
  getUnderlyingObjects(pointer, roots);
  const bool fromFrame = !roots.empty() && llvm::all_of(roots, [&](const Value *root) {
    auto *allocation = dyn_cast<AllocaInst>(root);
    return root == frame || (allocation && allocation->getAllocatedType()->isSized());
  });
  if (!fromFrame)
    fail(span, "a hidden address would cross yield without a relocatable owner", "E230");
  SmallVector<Use *> uses;
  for (auto &use : pointer->uses()) uses.push_back(&use);
  auto site = isa<PHINode>(pointer) ? pointer->getParent()->getFirstNonPHIIt()
                                    : std::next(pointer->getIterator());
  IRBuilder<> save(pointer->getParent(), site);
  auto *offset = cast<Instruction>(save.CreatePtrDiff(save.getInt8Ty(), pointer, frame));
  for (auto *use : uses) {
    auto *user = cast<Instruction>(use->getUser());
    auto *before = isa<PHINode>(user) ? cast<PHINode>(user)->getIncomingBlock(*use)->getTerminator() : user;
    IRBuilder<> restore(before);
    use->set(restore.CreateGEP(restore.getInt8Ty(), frame, offset));
  }
  DemoteRegToStack(*offset, false, allocaPoint);
}

} // namespace

bool Program::generatorBorrowed(Type *t, Span span, bool includeViews) {
  std::set<Type *> visited;
  auto contains = [&](auto &&self, Type *type) -> bool {
    if (!visited.insert(type).second) return false;
    if (type->scopedBorrow) return true;
    auto child = [&](Type *part) { return self(self, part); };
    switch (type->kind) {
    case Kind::Reference:
    case Kind::Interface:
      return true;
    case Kind::View:
      return includeViews;
    case Kind::Slice:
      return includeViews || !type->readOnly || child(type->parts[0]);
    case Kind::Tuple:
    case Kind::Optional:
    case Kind::Result:
    case Kind::Array:
    case Kind::Box:
      return std::ranges::any_of(type->parts, child);
    case Kind::Class:
      ensureSized(type, span);
      return std::ranges::any_of(type->fields, [&](const Field &field) { return child(field.type); });
    case Kind::Enum:
      ensureSized(type, span);
      return std::ranges::any_of(type->variants, [&](const Variant &variant) {
        return std::ranges::any_of(variant.fields, child);
      });
    case Kind::Closure:
      return std::ranges::any_of(type->captures, [&](const Capture &capture) {
        return capture.reference || child(capture.type);
      });
    default:
      return false;
    }
  };
  return contains(contains, t);
}

bool Body::generatorStaticView(ValueAt value, Span span) {
  if (hasStaticReadonlyView(value)) return true;
  if (value.local >= 0 && value.address == locals[value.local].slot &&
      locals[value.local].staticGeneratorView)
    return true;
  // Literal views and constant descriptors can prove static backing without
  // relying on a type name, a raw pointer cast, or a guessed origin.
  auto *constant = dyn_cast_or_null<Constant>(value.value);
  if (!constant) return false;
  auto staticPayload = [&](auto &&self, Type *type, Constant *data) -> bool {
    if (!p.generatorBorrowed(type, span)) return true;
    if (!data) return false;
    switch (type->kind) {
    case Kind::View:
    case Kind::Slice: {
      if (type->kind == Kind::Slice && !type->readOnly) return false;
      auto *ptr = data->getAggregateElement(0u);
      return ptr && (isa<GlobalVariable>(getUnderlyingObject(ptr)) || data->isNullValue());
    }
    case Kind::Optional:
    case Kind::Result: {
      auto *tag = dyn_cast_or_null<ConstantInt>(data->getAggregateElement(0u));
      if (!tag) return false;
      bool absent = type->kind == Kind::Optional ? tag->isZero() : !tag->isZero();
      return absent || self(self, type->parts.front(), data->getAggregateElement(1u));
    }
    case Kind::Tuple:
      for (unsigned i = 0; i < type->parts.size(); ++i)
        if (!self(self, type->parts[i], data->getAggregateElement(i))) return false;
      return true;
    default:
      return false;
    }
  };
  return staticPayload(staticPayload, value.type, constant);
}

void Body::validateGeneratorLoans(Span span) {
  // A statement's full-expression borrows are already finished. Compiler
  // reservations with no storage (including defer's loans) keep their
  // normal checker semantics; only their relocated captures survive.
  for (std::size_t s = 0; s + 1 < scopes.size(); ++s)
    for (int i : scopes[s]) {
      const auto &local = locals[i];
      if (!initialized[i]) continue;
      // Offsets relocate addresses, not immovable objects. A registered
      // action may use the inline slot only before this invocation suspends.
      if (local.deferredCall && deferredCalls[*local.deferredCall].requiresFixedFrame)
        fail(span, "an immovable deferred Value argument cannot remain active across yield", "E230");
      if (!local.slot || local.constant || local.relocatedDeferLoan) continue;
      if (!p.movable(local.type))
        fail(span, "immovable local '" + local.name + "' cannot remain active across yield", "E230");
      const auto &origin = bindingOrigin(i);
      if (local.reference || (p.generatorBorrowed(local.type, span) && !local.staticGeneratorView) ||
          (origin.raw && (origin.root >= 0 || origin.rawSources)))
        fail(span, "local '" + local.name + "' may borrow across yield; finish the borrow in an inner block", "E230");
    }
}

void Body::finishGenerator() {
  ir.CreateStore(ir.getInt32(generatorClosing), generatorState);
  clean(0);
  ir.CreateStore(ir.getInt32(generatorCompleted), generatorState);
  ir.CreateRet(Constant::getNullValue(fn->getReturnType()));
}

void Body::suspendGenerator(const Ast &node) {
  auto v = expression(node->children[0], generatorItem);
  if (!live()) return;
  if (v.origin.raw && v.origin.root >= 0)
    fail(node->span, "cannot yield an address into generator-owned storage", "E230");
  if (p.generatorBorrowed(v.type, node->span) && !generatorStaticView(v, node->span))
    fail(node->span, "yielded views require proven static backing", "E230");
  auto *item = read(v, node->span);
  clean(scopes.size() - 1);
  validateGeneratorLoans(node->span);

  auto *pending = block("yield.pending"), *resume = block("yield.resume"), *close = block("yield.close");
  generatorContinuations.push_back(resume);
  generatorContinuations.push_back(close);
  auto *pc = ir.getInt32(generatorNextState++);
  generatorDispatch->addCase(pc, pending);
  ir.CreateStore(pc, generatorState);
  Type *optional = p.aggregate(Kind::Optional, {generatorItem});
  ir.CreateRet(wrap(optional, item, true).value);

  ir.SetInsertPoint(pending);
  ir.CreateCondBr(fn->getArg(1), close, resume);
  ir.SetInsertPoint(close);
  finishGenerator();
  ir.SetInsertPoint(resume);
}

void Body::buildGenerator(FunctionEntry &entry) {
  const auto &decl = *entry.def.decl;
  unsafeDepth = decl.unsafe;
  functionName = decl.name;
  generatorItem = entry.generatorItem;
  generatorSpan = decl.span;
  auto *frame = cast<StructType>(entry.result->ir);
  auto *self = fn->getArg(0);
  self->setName("frame");
  auto *closing = fn->getArg(1);
  closing->setName("closing");

  // Use a zero-offset header until the complete frame layout is known.
  generatorState = self;
  auto *state = ir.CreateLoad(ir.getInt32Ty(), generatorState, "pc");
  auto *dispatch = block("dispatch"), *completed = block("completed");
  auto *created = block("created"), *start = block("start"), *discard = block("discard.parameters");
  auto *invalid = block("invalid.state");
  ir.CreateCondBr(ir.CreateICmpEQ(state, ir.getInt32(generatorCompleted)), completed, dispatch);
  ir.SetInsertPoint(completed);
  ir.CreateRet(Constant::getNullValue(fn->getReturnType()));
  ir.SetInsertPoint(dispatch);
  auto *valid = ir.CreateOr(ir.CreateICmpEQ(state, ir.getInt32(generatorCreated)),
                            ir.CreateICmpUGE(state, ir.getInt32(4)));
  guard(ir, valid);
  ir.CreateStore(ir.CreateSelect(closing, ir.getInt32(generatorClosing), ir.getInt32(generatorRunning)),
                 generatorState);
  generatorDispatch = ir.CreateSwitch(state, invalid);
  generatorDispatch->addCase(ir.getInt32(generatorCreated), created);
  ir.SetInsertPoint(invalid);
  ir.CreateCall(Intrinsic::getOrInsertDeclaration(p.module.get(), Intrinsic::trap));
  ir.CreateUnreachable();
  ir.SetInsertPoint(created);
  ir.CreateCondBr(closing, discard, start);

  ir.SetInsertPoint(start);
  std::vector<std::pair<Type *, Value *>> parameters;
  for (unsigned i = 0; i < decl.params.size(); ++i) {
    const auto &param = decl.params[i];
    auto *type = entry.parameters[i];
    if (param.comptime) {
      bindConstant(param.name, type, entry.constants.at(param.name).second, param.span);
    } else {
      int local = bind(param.name, type, true, nullptr, param.span);
      parameters.emplace_back(type, locals[local].slot);
      setAlive(local, true);
      indexLocal(local, param.span);
    }
  }
  for (const auto &param : decl.generics)
    if (param.comptime) {
      auto [type, value] = entry.constants.at(param.name);
      bindConstant(param.name, type, value, param.span);
    }
  auto result = sequence(decl.body, p.voidTy, false);
  if (live()) emitReturn(result, decl.body->span);

  ir.SetInsertPoint(discard);
  for (auto [type, slot] : llvm::reverse(parameters))
    drop(type, slot);
  ir.CreateStore(ir.getInt32(generatorCompleted), generatorState);
  ir.CreateRet(Constant::getNullValue(fn->getReturnType()));

  // Continuations introduce predecessors that do not execute the previous
  // invocation's SSA definitions. Spill just the affected registers before
  // assigning slots to frame fields. Ordinary loop counters and evaluated
  // bounds are values, never addresses into the previous invocation.
  DominatorTree dominance(*fn);
  SmallVector<Instruction *> spills;
  for (auto &block : *fn)
    for (auto &instruction : block)
      if (!isa<AllocaInst>(instruction) &&
          llvm::any_of(instruction.uses(), [&](const Use &use) { return !dominance.dominates(&instruction, use); }))
        spills.push_back(&instruction);
  for (auto *instruction : spills) {
    auto point = fn->getEntryBlock().getTerminator()->getIterator();
    if (!instruction->getType()->isSized())
      fail(decl.span, "recursive by-value layout of generator frame '" + entry.result->name + "'", "E230");
    if (instruction->getType()->isPointerTy()) spillAddress(instruction, self, point, decl.span);
    else if (auto *phi = dyn_cast<PHINode>(instruction)) DemotePHIToStack(phi, point);
    else DemoteRegToStack(*instruction, false, point);
  }

  SmallVector<AllocaInst *> slots;
  std::vector<llvm::Type *> layout{ir.getInt32Ty()};
  std::map<Value *, unsigned> fields;
  for (auto &instruction : fn->getEntryBlock())
    if (auto *slot = dyn_cast<AllocaInst>(&instruction)) {
      auto *type = slot->getAllocatedType();
      if (!type->isSized()) {
        if (llvm::any_of(parameters, [&](const auto &param) { return param.second == slot; }) ||
            crossesSuspension(slot, generatorContinuations))
          fail(decl.span, "recursive by-value layout of generator frame '" + entry.result->name + "'", "E230");
        p.deferredStackAlignment.push_back(slot);
        continue;
      }
      // The frame must preserve explicit alloca alignment as well as the
      // natural alignment of its allocated type. A zero-length array carries
      // alignment without adding a live field or changing slot contents.
      const auto required = slot->getAlign();
      const auto &targetLayout = p.module->getDataLayout();
      if (required > targetLayout.getABITypeAlign(type)) {
        if (required.value() > std::numeric_limits<unsigned>::max())
          fail(decl.span, "generator slot alignment cannot be represented in its frame", "E290");
        auto *carrier = FixedVectorType::get(ir.getInt8Ty(), static_cast<unsigned>(required.value()));
        if (targetLayout.getABITypeAlign(carrier) < required)
          fail(decl.span, "generator slot alignment cannot be represented on this target", "E290");
        layout.push_back(ArrayType::get(carrier, 0));
      }
      fields.emplace(slot, layout.size());
      layout.push_back(type);
      slots.push_back(slot);
    }
  frame->setBody(layout);
  IRBuilder<> address(cast<Instruction>(state));
  IRBuilder<> factory(BasicBlock::Create(p.context, "entry", entry.ir));
  Value *initial = Constant::getNullValue(frame);
  for (unsigned i = 0; i < parameters.size(); ++i)
    initial = factory.CreateInsertValue(initial, entry.ir->getArg(i), fields.at(parameters[i].second));
  factory.CreateRet(initial);
  for (auto *slot : slots) {
    auto *field = address.CreateStructGEP(frame, self, fields.at(slot), slot->getName() + ".frame");
    slot->replaceAllUsesWith(field);
    slot->eraseFromParent();
  }
}

} // namespace vqr::detail
