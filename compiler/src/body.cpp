#include "compiler_internal.hpp"

#include <llvm/Analysis/ValueTracking.h>
#include <llvm/Support/SaveAndRestore.h>

#include <tuple>

namespace vqr::detail {

Body::Body(Program &p, const File &f, Function *fn, Type *result, Types generics, bool constant, Type *owner)
    : ir(p.context), p(p), file(f), fn(fn), result(result), generics(std::move(generics)),
      evaluating(constant), owner(owner) {
  ir.SetInsertPoint(block("entry"));
  enter();
}

BasicBlock *Body::block(std::string_view name) {
  return BasicBlock::Create(p.context, StringRef(name), fn);
}

AllocaInst *Body::rawSlot(llvm::Type *t, std::string_view name) {
  IRBuilder<> entry(&fn->getEntryBlock(), fn->getEntryBlock().getFirstInsertionPt());
  if (!t->isSized())
    return entry.Insert(new AllocaInst(t, p.module->getDataLayout().getAllocaAddrSpace(), nullptr, Align(1)),
                        StringRef(name));
  return entry.CreateAlloca(t, nullptr, StringRef(name));
}

AllocaInst *Body::slot(Type *t, std::string_view name) {
  return rawSlot(p.storage(t), name);
}

AllocaInst *Body::cleanupOrder() {
  auto *order = rawSlot(ir.getInt32Ty(), "drop.order");
  if (!generatorItem) {
    IRBuilder<> entry(order->getParent(), std::next(order->getIterator()));
    entry.CreateStore(ir.getInt32(0), order);
  }
  ir.CreateStore(ir.getInt32(0), order);
  return order;
}

int Body::findLocal(std::string_view name) const {
  for (std::size_t depth = scopes.size(); depth > firstVisibleScope; --depth) {
    for (auto i : llvm::reverse(scopes[depth - 1])) if (locals[i].name == name) return i;
    for (const auto &alias : llvm::reverse(packAliases)) if (alias.scope == depth - 1 && alias.name == name) return alias.local;
  }
  return -1;
}

int Body::bind(std::string name, Type *t, bool writable, Value *initial, Span span,
               std::optional<std::size_t> targetScope, Value *constructedAddress) {
  const bool reference = t->kind == Kind::Reference;
  Type *referenceType = nullptr;
  if (reference) {
    if (!initial) fail(span, "reference binding requires an initialized reference");
    // Retain the call-only mode; never expose it as an ordinary reference.
    referenceType = scopedCallableInput(t) ? t : p.reference(t->parts[0], t->readOnly);
    writable = !t->readOnly;
    t = t->parts[0];
  }
  if (name == "_") name = " <discarded parameter " + std::to_string(locals.size()) + ">";
  auto scope = targetScope.value_or(scopes.size() - 1);
  if (std::ranges::any_of(scopes[scope], [&](int i) { return locals[i].name == name && !initialized[i].ended(); }))
    fail(span, "duplicate local '" + name + "'");
  int i = static_cast<int>(locals.size());
  // A directly constructed object already owns this storage; registering
  // the binding must not load it into an SSA value or copy it elsewhere.
  assert(!constructedAddress || (!reference && !initial));
  auto *address = reference ? initial : constructedAddress ? constructedAddress : slot(t, name);
  auto *order = !reference && p.drops(t) ? cleanupOrder() : nullptr;
  locals.push_back({std::move(name), t, address, order, nullptr, reference, scope, writable});
  locals.back().reference = referenceType;
  scopes[scope].push_back(i);
  initialized.resize(locals.size(), false);
  if (!reference && initial && t != p.voidTy) ir.CreateStore(initial, address);
  setAlive(i, initial != nullptr || constructedAddress);
  return i;
}

const Body::ReceiverField *Body::receiverField(int local) const {
  auto field = std::ranges::find(consumedFields, local, &ReceiverField::local);
  return field != consumedFields.end() ? &*field : nullptr;
}

void Body::requireCompleteReceiver(Span span) {
  if (std::ranges::any_of(consumedFields, [&](const auto &field) { return !initialized[field.local]; }))
    fail(span, "cannot use a partially moved receiver as a whole", "E230");
}

void Body::requireInit(ValueAt v, Span span) {
  if (consumedSelf >= 0 && v.local == consumedSelf)
    requireCompleteReceiver(span);
  if (v.local >= 0 && !initialized[v.local])
    fail(span, "local '" + locals[v.local].name + "' is not initialized on every incoming path (uninitialized or moved)", "E230");
}

bool Borrow::protects(int owner) const {
  return root == owner || (alternatives && std::ranges::binary_search(*alternatives, owner));
}

static Borrow capturePath(const CapturedLoan &capture) {
  Borrow origin{capture.root, capture.via, false, {}, capture.fields};
  origin.subposition = capture.subposition;
  origin.canProjectFields = capture.canProjectFields;
  return origin;
}

bool Borrow::overlaps(int owner, const Borrow &access) const {
  if (!protects(owner)) return false;
  if (captures)
    return std::ranges::any_of(*captures, [&](const CapturedLoan &loan) {
      return capturePath(loan).overlaps(owner, access);
    });
  if (access.captures)
    return std::ranges::any_of(*access.captures, [&](const CapturedLoan &reference) {
      return reference.root == owner && overlaps(owner, capturePath(reference));
    });
  if (alternatives || access.alternatives || raw || access.raw) return true;
  const auto [loanField, accessField] = std::ranges::mismatch(fields, access.fields);
  return loanField == fields.end() || accessField == access.fields.end();
}

bool Borrow::operator==(const Borrow &other) const {
  if (root != other.root || via != other.via || raw != other.raw || fields != other.fields ||
      checkedView != other.checkedView || canProjectFields != other.canProjectFields ||
      untrackedSliceElement != other.untrackedSliceElement || subposition != other.subposition ||
      independentHeap != other.independentHeap || allRawOriginsLocal != other.allRawOriginsLocal ||
      heapAllocation != other.heapAllocation || addressValueParameter != other.addressValueParameter)
    return false;
  return (rawSources == other.rawSources || (rawSources && other.rawSources && *rawSources == *other.rawSources)) &&
         (elements == other.elements || (elements && other.elements && *elements == *other.elements)) &&
         (alternatives == other.alternatives ||
          (alternatives && other.alternatives && *alternatives == *other.alternatives)) &&
         (captures == other.captures ||
          (captures && other.captures && *captures == *other.captures));
}

static void appendCapturePaths(std::vector<CapturedLoan> &loans, const Borrow &source, bool exclusive) {
  if (source.captures) {
    loans.insert(loans.end(), source.captures->begin(), source.captures->end());
  } else {
    loans.push_back({source.root, source.via, source.alternatives ? std::vector<unsigned>{} : source.fields, exclusive,
                     source.alternatives ? -1 : source.subposition, -1,
                     source.canProjectFields && !source.alternatives});
    if (source.alternatives)
      for (auto alternative : *source.alternatives)
        loans.push_back({alternative, source.via, {}, exclusive, -1, -1, false});
  }
}

Borrow Body::captureBorrow(std::vector<CapturedLoan> loans, int carrier) {
  if (loans.empty()) return {};
  std::ranges::sort(loans, [](const CapturedLoan &left, const CapturedLoan &right) {
    return std::tie(left.root, left.via, left.fields, left.exclusive, left.subposition, left.captureIndex,
                    left.canProjectFields) <
           std::tie(right.root, right.via, right.fields, right.exclusive, right.subposition, right.captureIndex,
                    right.canProjectFields);
  });
  auto equal = std::ranges::unique(loans);
  loans.erase(equal.begin(), equal.end());
  std::vector<int> roots;
  for (const auto &loan : loans)
    roots.push_back(loan.root);
  std::ranges::sort(roots);
  auto tail = std::ranges::unique(roots);
  roots.erase(tail.begin(), tail.end());
  Borrow result{roots.front(), carrier};
  if (roots.size() > 1) {
    roots.erase(roots.begin());
    result.alternatives = std::make_shared<const std::vector<int>>(std::move(roots));
  }
  result.captures = std::make_shared<const std::vector<CapturedLoan>>(std::move(loans));
  return result;
}

Borrow Body::joinBorrow(Borrow left, Borrow right, Type *type, Span span) {
  if (left == right) return left;
  if (left.root < 0 || right.root < 0 || left.raw || right.raw ||
      (type->kind != Kind::Reference && !p.copyable(type)))
    fail(span, "reference alternatives must have compatible borrow sources", "E230");
  if (left.captures || right.captures) {
    std::vector<CapturedLoan> loans;
    appendCapturePaths(loans, left, false);
    appendCapturePaths(loans, right, false);
    if (std::ranges::any_of(loans, &CapturedLoan::exclusive))
      fail(span, "cannot merge alternatives carrying exclusive closure captures", "E230");
    return captureBorrow(std::move(loans), left.via == right.via ? left.via : -1);
  }
  std::vector<int> roots;
  for (const auto &source : {left, right}) {
    roots.push_back(source.root);
    if (source.alternatives)
      roots.insert(roots.end(), source.alternatives->begin(), source.alternatives->end());
  }
  std::ranges::sort(roots);
  auto tail = std::ranges::unique(roots);
  roots.erase(tail.begin(), tail.end());
  auto primary = roots.front();
  auto via = left.via == right.via ? left.via : -1;
  Borrow merged{primary, via};
  if (roots.size() != 1) {
    roots.erase(roots.begin());
    merged.alternatives = std::make_shared<const std::vector<int>>(std::move(roots));
  }
  merged.checkedView = left.checkedView && right.checkedView;
  merged.canProjectFields = false;
  return merged;
}

void Body::noteReceiverPointerRead(ValueAt value, bool invokesReceiver) {
  // The entry block has no predecessor and this access precedes its first
  // branch. We do not infer an unconditional access from a later branch.
  // Projecting a position is not itself a read. A method call on that
  // position is an actual access, even inside an enclosing projection.
  if (!deferredCleanup && (invokesReceiver || !positionContext) && value.receiverPointerField >= 0 &&
      ir.GetInsertBlock() == &fn->getEntryBlock())
    entryReceiverPointerReads.insert(static_cast<unsigned>(value.receiverPointerField));
}

void Body::checkAccess(ValueAt v, bool write, Span span) {
  // Payload loans protect referents, not the carrier's own bytes.
  // Check the carrier's own slot independently of its referents.
  if (v.local >= 0 && (v.type->kind == Kind::Tuple || v.type->scopedBorrow) &&
      p.hasReference(v.type) &&
      !locals[v.local].reference && v.address == locals[v.local].slot && v.origin.root != v.local)
    checkRootAccess(v.local, {v.local}, write, span);
  bool ownSlot =
      v.origin.raw && v.local >= 0 && !locals[v.local].reference && v.address == locals[v.local].slot;
  if (!ownSlot) {
    requireSubposition(v.origin, span);
    if (v.origin.heapAllocation >= 0 && !stillOwnsAllocation(v.origin.root, v.origin.heapAllocation) &&
        (v.origin.raw || hasLiveAllocationOwner(v.origin.heapAllocation)))
      return; // A previous Box slot no longer controls this allocation.
  }
  int root = !ownSlot && v.origin.root >= 0 ? v.origin.root : v.local;
  if (root < 0) return;
  if (!ownSlot && v.origin.captures) {
    // Moving/retaining a carrier never upgrades a shared captured referent
    // to a write. Its own local slot is checked separately on writes.
    for (const auto &capture : *v.origin.captures) {
      auto path = capturePath(capture);
      requireSubposition(path, span);
      checkRootAccess(capture.root, path, write && capture.exclusive, span, v.origin.via);
    }
    return;
  }
  checkRootAccess(root, v.origin, write, span);
  if (!ownSlot && v.origin.alternatives)
    for (int alternative : *v.origin.alternatives)
      checkRootAccess(alternative, v.origin, write, span);
}

bool Body::hasReceiverReservation(const ValueAt &v) const {
  auto overlaps = [&](const Borrow &loan) {
    int root = v.origin.root >= 0 ? v.origin.root : v.local;
    return (root >= 0 && loan.overlaps(root, v.origin)) ||
           (v.origin.alternatives && std::ranges::any_of(*v.origin.alternatives, [&](int alternative) {
              return loan.overlaps(alternative, v.origin);
            }));
  };
  for (const auto &scope : scopes)
    for (int id : scope)
      if (initialized[id] && locals[id].receiverReservation && overlaps(locals[id].origin)) return true;
  return false;
}

bool Body::requireLiveRoot(int root, bool raw, Span span) {
  const auto scope = locals[root].scope;
  const bool inScope = scope < scopes.size() && std::ranges::find(scopes[scope], root) != scopes[scope].end();
  if (root == consumedSelf) requireCompleteReceiver(span);
  if (initialized[root].mayHaveEnded()) {
    if (locals[root].borrowedParameter && inScope) return true;
    fail(span, "the target lifetime has ended after drop", "E230");
  }
  const bool field = receiverField(root) != nullptr;
  if (!initialized[root] || !inScope || (field && !initialized[consumedSelf])) {
    if (raw && !field && root != consumedSelf) return false;
    if (!inScope) fail(span, "reference would outlive its owner", "E230");
    fail(span, "borrowed owner is no longer initialized (moved or uninitialized)", "E230");
  }
  return true;
}

void Body::recheckCallBorrow(const Borrow &origin, Span span, ArrayRef<int> transferredBoxes) {
  requireSubposition(origin, span);
  // An owning argument keeps its Box allocation alive after the source
  // slot has been moved from. Only a direct transfer proves that relationship.
  if (origin.independentHeap && std::ranges::find(transferredBoxes, origin.root) != transferredBoxes.end()) return;
  if (origin.heapAllocation >= 0 && hasLiveAllocationOwner(origin.heapAllocation)) return;
  if (origin.root >= 0 && !origin.raw && !origin.alternatives && !origin.captures)
    requireLiveRoot(origin.root, false, span);
}

void Body::checkRootAccess(int root, Borrow origin, bool write, Span span, int carrier) {
  const bool untrackedRaw = origin.raw && (origin.subposition < 0 || root != origin.root);
  if (!requireLiveRoot(root, untrackedRaw, span)) return;
  if (locals[root].deferOuter >= 0)
    deferredCaptureWrites[locals[root].deferOuter] |= write;
  if (write && locals[root].lambdaCapture >= 0 && closure->callableReceiver == ParameterMode::In)
    closure->callableReceiver = ParameterMode::Mut;
  if (!p.options.auditBorrows) return;
  for (const auto &scope : scopes)
    for (int id : scope) {
      const auto &loan = locals[id];
      if (id == root || !initialized[id] || !loan.origin.overlaps(root, origin) || loan.origin.raw ||
          (!loan.reference && !p.hasReference(loan.type) && !loan.origin.checkedView))
        continue;
      auto through = [&](int via) {
        while (via >= 0 && via != id)
          via = locals[via].origin.via;
        return via == id;
      };
      if (through(origin.via) || through(carrier)) continue;
      const bool exclusive = loan.origin.captures
          ? std::ranges::any_of(*loan.origin.captures, [&](const CapturedLoan &capture) {
              return capture.exclusive && capturePath(capture).overlaps(root, origin);
            })
          : loan.reference ? !loan.reference->readOnly : !p.copyable(loan.type);
      if (write || exclusive)
        fail(span, "access conflicts with active borrow of '" + locals[root].name + "'", "E230");
    }
}

void Body::trackSubposition(Borrow &origin) {
  if (origin.root < 0 || !origin.canProjectFields || origin.alternatives) return;
  const auto scope = locals[origin.root].scope;
  if (scope >= scopes.size() || std::ranges::find(scopes[scope], origin.root) == scopes[scope].end()) return;
  for (auto id : llvm::reverse(scopes[scope])) {
    const auto life = initialized[id].life;
    if ((life == BindingState::Life::Alive || life == BindingState::Life::Uninitialized) &&
        locals[id].storageOwner == origin.root && locals[id].storagePath == origin.fields) {
      // A sibling edge can already have assigned an identity to this exact
      // position. Reuse it only when the current edge never invalidated it.
      initialized[id] = true;
      origin.subposition = id;
      return;
    }
  }
  auto id = borrowSlot(p.voidTy, scope);
  locals[id].storageOwner = origin.root;
  locals[id].storagePath = origin.fields;
  origin.subposition = id;
}

bool Body::rawSourceEnded(const RawAddressSource &source, ArrayRef<BindingState> states) const {
  auto invalidated = [&](int id) {
    return id >= 0 && static_cast<std::size_t>(id) < states.size() &&
           states[id].life == BindingState::Life::Invalidated;
  };
  if (source.endedOnSelection) return true;
  // A Box's former owner can end without ending its independent allocation.
  if (source.allocation >= 0) return invalidated(source.allocation);
  if (invalidated(source.subposition)) return true;
  // Moving a value leaves its complete slot available for reinitialization.
  // Ending an owned binding is permanent; dropping a borrow only ends its name.
  return source.root >= 0 && static_cast<std::size_t>(source.root) < states.size() &&
         !locals[source.root].borrowedParameter && !locals[source.root].refCapture &&
         locals[source.root].lambdaCapture < 0 && states[source.root].ended();
}

void Body::requireSubposition(const Borrow &origin, Span span) {
  if (origin.rawSources && std::ranges::all_of(*origin.rawSources, [&](const RawAddressSource &source) {
        return rawSourceEnded(source, initialized);
      }))
    fail(span, "all possible address targets have ended", "E230");
  if (origin.heapAllocation >= 0 && initialized[origin.heapAllocation].life == BindingState::Life::Invalidated)
    fail(span, "the Box allocation lifetime has ended", "E230");
  if (origin.subposition >= 0 && !initialized[origin.subposition])
    fail(span, "the projected storage position was invalidated by replacement or move", "E230");
}

void Body::invalidateSubpositions(ValueAt destination, Span span) {
  const bool ownSlot = destination.local >= 0 && !locals[destination.local].reference &&
                       destination.address == locals[destination.local].slot;
  const auto &origin = destination.origin;
  if (!ownSlot && (!origin.canProjectFields || origin.alternatives)) return;
  const int owner = ownSlot || origin.root < 0 ? destination.local : origin.root;
  if (owner < 0) return;
  const auto path = ownSlot ? ArrayRef<unsigned>{} : ArrayRef<unsigned>{origin.fields};
  for (auto id : scopes[locals[owner].scope]) {
    const auto &local = locals[id];
    if (local.storageOwner != owner || local.storagePath.size() <= path.size() ||
        !std::equal(path.begin(), path.end(), local.storagePath.begin()))
      continue;
    for (const auto &scope : scopes) {
      if (std::ranges::any_of(scope, [&](auto holder) {
            const auto &loan = locals[holder];
            return loan.deferredLoan && initialized[holder] &&
                   (loan.origin.subposition == id ||
                    (loan.origin.captures && std::ranges::any_of(*loan.origin.captures,
                        [&](const auto &capture) { return capture.subposition == id; })));
          }))
        fail(span, "this change invalidates a storage position retained by defer", "E230");
    }
    initialized[id].life = BindingState::Life::Invalidated;
  }
}

void Body::invalidateOwnedAddresses(ValueAt owner) {
  int root = owner.origin.root >= 0 ? owner.origin.root : owner.local;
  if (root < 0 || !p.drops(locals[root].type)) return;
  for (std::size_t i = 0; i < locals.size(); ++i) {
    const auto &origin = bindingOrigin(i);
    if (origin.raw && origin.subposition < 0 && origin.heapAllocation < 0 &&
        origin.protects(root)) setBindingOrigin(i, {});
  }
}

bool Body::tracksAddressPayload(int id) const {
  const auto &local = locals[id];
  return local.slot && !local.reference && !local.fixedAlias && !local.refCapture &&
         (local.type->kind == Kind::Pointer ||
          (isFixedAddressAggregate(local.type) && !p.hasReference(local.type)));
}

const Borrow &Body::bindingOrigin(int id) const {
  if (!tracksAddressPayload(id)) return locals[id].origin;
  static const Borrow unknown{};
  const auto &payload = initialized[id].addressPayload;
  return payload ? *payload : unknown;
}

void Body::setBindingOrigin(int id, Borrow origin) {
  if (tracksAddressPayload(id)) {
    initialized[id].addressPayload = origin == Borrow{} ? nullptr
        : std::make_shared<const Borrow>(std::move(origin));
  } else {
    locals[id].origin = std::move(origin);
  }
}

Borrow Body::storedBorrow(const ValueAt &value) const {
  if (!value.address || value.constructedInPlace) return value.origin;
  if (value.local >= 0 && value.address == locals[value.local].slot &&
      !locals[value.local].reference)
    return bindingOrigin(value.local);

  const auto &place = value.origin;
  if (place.root < 0 || place.alternatives || place.captures || !place.canProjectFields ||
      place.independentHeap)
    return {};
  const auto &local = locals[place.root];
  const Borrow *stored = &bindingOrigin(place.root);
  if (place.fields.empty())
    return local.type == value.type && !local.reference ? *stored : Borrow{};
  for (unsigned field : place.fields) {
    if (!stored->elements) return {};
    auto element = stored->elements->find(field);
    if (element == stored->elements->end()) return {};
    stored = &element->second;
  }
  return *stored;
}

static Borrow replaceAddressElement(Borrow origin, ArrayRef<unsigned> path, Borrow replacement) {
  if (path.empty()) return replacement;
  const auto index = path.front();
  auto fields = origin.elements ? *origin.elements : std::map<unsigned, Borrow>{};
  const auto previous = fields.find(index);
  auto child = replaceAddressElement(previous != fields.end() ? previous->second : Borrow{},
                                     path.drop_front(), std::move(replacement));
  if (child == Borrow{}) fields.erase(index);
  else fields.insert_or_assign(index, std::move(child));
  origin.elements = fields.empty() ? nullptr
      : std::make_shared<const std::map<unsigned, Borrow>>(std::move(fields));
  return origin;
}

bool Body::stillOwnsAllocation(int owner, int allocation) const {
  return owner >= 0 && initialized[owner].ownedAllocations &&
         std::ranges::find(*initialized[owner].ownedAllocations, allocation) != initialized[owner].ownedAllocations->end();
}

bool Body::hasLiveAllocationOwner(int allocation) const {
  return std::ranges::any_of(initialized, [&](const BindingState &state) {
    return state && state.ownedAllocations &&
           std::ranges::find(*state.ownedAllocations, allocation) != state.ownedAllocations->end();
  });
}

void Body::endOwnedAllocations(int owner) {
  if (!initialized[owner] || !initialized[owner].ownedAllocations) return;
  for (int allocation : *initialized[owner].ownedAllocations)
    initialized[allocation].life = BindingState::Life::Invalidated;
  initialized[owner].ownedAllocations.reset();
}

void Body::exposeBorrowContents(int owner) {
  if (owner < 0) return;
  // Creating an opaque writable path gives up the proof of which holder
  // owns the allocation. It does not end the lifetime of the allocation.
  initialized[owner].ownedAllocations.reset();
  if (locals[owner].addressExposed ||
      (!carriesBorrow(locals[owner].type) && !bindingOrigin(owner).elements &&
       !p.drops(locals[owner].type))) return;
  locals[owner].addressExposed = true;
  exposedBorrowContents.push_back(owner);
}

void Body::forgetExposedBorrowContents() {
  for (auto owner : exposedBorrowContents) {
    auto &local = locals[owner];
    local.origin.elements.reset();
    // An opaque mutation can transfer ownership rather than destroy it.
    initialized[owner].ownedAllocations.reset();
    if (tracksAddressPayload(owner) || (local.type->kind == Kind::Pointer && !local.reference))
      setBindingOrigin(owner, {});
  }
}

void Body::recordBorrow(int id, ValueAt v, Span span) {
  if (p.hasReference(v.type) || locals[id].reference || v.origin.checkedView) {
    if (v.temporaryBorrow)
      fail(span, "borrow from a temporary cannot escape this expression; bind the owner first", "E230");
    const auto outlivesOwner = [&](int root) { return root >= 0 && locals[root].scope > locals[id].scope; };
    if (outlivesOwner(v.origin.root) ||
        (v.origin.alternatives && std::ranges::any_of(*v.origin.alternatives, outlivesOwner)))
      fail(span, "reference would outlive its owner", "E230");
    v.origin.raw = false;
    bool mutableLoan = !v.origin.checkedView &&
                       (locals[id].reference ? !locals[id].reference->readOnly : !p.copyable(v.type));
    checkAccess(v, mutableLoan, span);
    locals[id].noBorrowPayload = !(v.origin.checkedView ? v.hasViewPayload() : v.hasBorrowPayload());
  }
  if (p.hasReference(v.type) || locals[id].reference || carriesBorrow(v.type) || v.type->kind == Kind::Class) {
    setBindingOrigin(id, (v.type->kind == Kind::Pointer || v.type->kind == Kind::Tuple ||
                          v.type->kind == Kind::Array || v.type->kind == Kind::Class ||
                          v.type->kind == Kind::Enum) && !locals[id].reference && !p.hasReference(v.type)
        ? storedBorrow(v) : v.origin);
  }
}

int Body::borrowSlot(Type *type, std::size_t scope) {
  // The loan needs a lexical slot in the checker, but no copy in native storage.
  const auto local = static_cast<int>(locals.size());
  locals.push_back({" <borrow loan>", type, nullptr, nullptr, nullptr, false, scope, false});
  scopes[scope].push_back(local);
  initialized.push_back(true);
  return local;
}

int Body::pinBorrow(ValueAt value, Span span, std::size_t scope) {
  const auto local = borrowSlot(value.type, scope);
  recordBorrow(local, value, span);
  return local;
}

void Body::holdBorrow(Borrow &combined, ValueAt value, Value *stored, Span span) {
  if (value.origin.root < 0)
    fail(span, "borrowed value requires a tracked owner", "E230");
  auto loan = bind(" <value borrow " + std::to_string(locals.size()) + ">", value.type, false, stored, span);
  recordBorrow(loan, value, span);
  combined = combined.root < 0 ? value.origin : joinBorrow(combined, value.origin, value.type, span);
}

void Body::holdCaptureBorrow(std::vector<CapturedLoan> &loans, ValueAt value, int captureIndex, Span span) {
  if (value.origin.root < 0 || value.origin.raw)
    fail(span, "borrowed capture requires a tracked owner", "E230");
  pinBorrow(value, span, scopes.size() - 1);
  auto start = loans.size();
  appendCapturePaths(loans, value.origin, value.type->kind == Kind::Reference && !value.type->readOnly);
  for (auto &loan : llvm::drop_begin(loans, start)) loan.captureIndex = captureIndex;
}

void Body::mergeValueBorrow(Borrow &combined, bool &payload, ValueAt value, Span span,
                            const BindingStates *incoming) {
  const auto &edge = incoming ? *incoming : initialized;
  const auto allLocal = [&](const Borrow &source) {
    if (!source.raw) return false;
    if (source.allRawOriginsLocal) return true;
    // The lifetime of an independent allocation or a closure environment
    // is not established by the lexical lifetime of its current handle.
    if (source.independentHeap || source.captures) return false;
    const auto local = [&](int id) {
      return id >= 0 && !locals[id].borrowedParameter && !locals[id].refCapture &&
             locals[id].lambdaCapture < 0;
    };
    return local(source.root) &&
           (!source.alternatives || std::ranges::all_of(*source.alternatives, local));
  };
  auto mergeRaw = [&](Borrow &result, bool &seen, Borrow origin, bool preserveEscapeProof) {
    // Capture permanent invalidations while the producing edge still has
    // its own binding state. Keep live and unknown candidates in the join.
    if (origin.raw && !origin.alternatives && !origin.captures) {
      if (origin.rawSources) {
        auto sources = *origin.rawSources;
        for (auto &source : sources) source.endedOnSelection = rawSourceEnded(source, edge);
        if (sources != *origin.rawSources)
          origin.rawSources = std::make_shared<const std::vector<RawAddressSource>>(std::move(sources));
      } else if (origin.root >= 0 || origin.heapAllocation >= 0) {
        RawAddressSource source{origin.root, origin.subposition, origin.heapAllocation};
        if ((!origin.independentHeap || source.allocation >= 0) && rawSourceEnded(source, edge)) {
          source.endedOnSelection = true;
          origin.rawSources = std::make_shared<const std::vector<RawAddressSource>>(1, source);
        }
      }
    }
    if (!seen) result = origin;
    else if (result != origin) {
      const bool local = preserveEscapeProof && allLocal(result) && allLocal(origin);
      std::vector<RawAddressSource> sources;
      auto collect = [&](const Borrow &candidate) {
        if (!candidate.raw || candidate.alternatives || candidate.captures) return false;
        auto append = [&](RawAddressSource source) {
          auto same = std::ranges::find_if(sources, [&](const RawAddressSource &known) {
            return known.root == source.root && known.subposition == source.subposition &&
                   known.allocation == source.allocation;
          });
          if (same == sources.end()) sources.push_back(source);
          else same->endedOnSelection &= source.endedOnSelection;
        };
        if (candidate.rawSources) {
          for (const auto &source : *candidate.rawSources) append(source);
          return true;
        }
        if (candidate.root < 0 && candidate.heapAllocation < 0) return false;
        // A heap identity may be unknown even when we know the Box slot.
        if (candidate.independentHeap && candidate.heapAllocation < 0) return false;
        append({candidate.root, candidate.subposition, candidate.heapAllocation});
        return true;
      };
      const bool complete = collect(result) && collect(origin);
      result = {};
      result.raw = local || complete;
      result.allRawOriginsLocal = local;
      if (complete)
        result.rawSources = std::make_shared<const std::vector<RawAddressSource>>(std::move(sources));
    }
    // Count unknown incoming addresses as possible values, not absent payloads.
    seen = true;
  };
  if (value.type->kind == Kind::Pointer) {
    mergeRaw(combined, payload, storedBorrow(value), true);
    return;
  }
  if (isFixedAddressAggregate(value.type) && !p.hasReference(value.type)) {
    // Shape is fixed across edges. Merge the address payload of each
    // position separately, sampling invalidation on the producing edge.
    // An unknown address in any edge erases only that position's proof.
    auto mergeElements = [&](auto &&self, Type *type, Borrow &result, bool seen, const Borrow &origin) -> void {
      if (!isFixedAddressAggregate(type)) {
        if (type->kind == Kind::Pointer || isDirectOrWrappedStorageView(type) || addressWrapperPayload(type))
          mergeRaw(result, seen, origin.raw ? origin : Borrow{}, true);
        else
          result = {};
        return;
      }
      const auto prior = std::move(result.elements);
      result = {};
      if (!origin.elements || (seen && !prior)) return;
      std::map<unsigned, Borrow> elements;
      for (const auto &[index, incomingOrigin] : *origin.elements) {
        Borrow field;
        if (seen) {
          auto previous = prior->find(index);
          if (previous == prior->end()) continue;
          field = previous->second;
        }
        auto *elementType = type->kind == Kind::Array ? type->parts.front() : type->parts[index];
        self(self, elementType, field, seen, incomingOrigin);
        if (field.raw || field.elements) elements.emplace(index, std::move(field));
      }
      if (!elements.empty())
        result.elements = std::make_shared<const std::map<unsigned, Borrow>>(std::move(elements));
    };
    mergeElements(mergeElements, value.type, combined, payload, storedBorrow(value));
    payload = true;
    return;
  }
  const auto rawOrigin = [&] { return value.origin.raw ? value.origin : Borrow{}; };
  if (p.checkedViewResult(value.type)) {
    // Null and error branches carry no view. A successful empty slice still has an owner.
    if (p.wrappedReadonlyView(value.type) && !value.origin.checkedView && !value.hasViewPayload()) return;
    if (payload && combined.checkedView != value.origin.checkedView)
      fail(span, "checked and untracked views cannot be merged", "E230");
    if (value.origin.checkedView) {
      combined = payload ? joinBorrow(combined, value.origin, value.type, span) : value.origin;
      payload = true;
    } else {
      mergeRaw(combined, payload, rawOrigin(), true);
    }
    return;
  }
  if (!p.hasReference(value.type) && carriesBorrow(value.type) && value.hasBorrowPayload()) {
    mergeRaw(combined, payload, rawOrigin(), isDirectOrWrappedStorageView(value.type));
    return;
  }
  if (!p.hasReference(value.type) || !value.hasBorrowPayload()) return;
  combined = payload ? joinBorrow(combined, value.origin, value.type, span) : value.origin;
  payload = true;
}

ValueAt Body::referenceName(int id, Span span) {
  const auto &local = locals[id];
  if (scopedCallableInput(local.reference))
    fail(span, "a scoped callable parameter cannot be used as a reference value", "E230");
  if (!initialized[id]) fail(span, "reference is not initialized", "E230");
  auto origin = local.origin;
  origin.via = id;
  return {local.reference, local.slot, nullptr, false, -1, false, false, origin};
}

ValueAt Body::dereference(ValueAt v, Span span, bool implicit) {
  auto *t = v.type;
  if (t->kind == Kind::Box) {
    if (!v.address) {
      auto id = bind(" <borrowed box " + std::to_string(locals.size()) + ">", t, true, read(v, span), span,
                     temporaryScope);
      v = {t, nullptr, locals[id].slot, true, id, true, true};
    }
    auto *raw = read(v, span, false);
    if (v.origin.root < 0) v.origin.root = v.local;
    v.origin.raw = false;
    // The heap allocation has a distinct identity from the slot holding its Box.
    v.origin.canProjectFields = false;
    v.origin.independentHeap = true;
    if (v.local >= 0 && v.address == locals[v.local].slot && !locals[v.local].reference &&
        initialized[v.local].ownedAllocations && initialized[v.local].ownedAllocations->size() == 1)
      v.origin.heapAllocation = initialized[v.local].ownedAllocations->front();
    return {t->parts[0],
            nullptr,
            ir.CreateExtractValue(raw, 0),
            v.writable,
            -1,
            true,
            v.temporaryBorrow,
            v.origin};
  }
  if (t->kind != Kind::Pointer && t->kind != Kind::Reference)
    fail(span, "dereference requires a pointer, reference or Box");
  // Only the compiler-bound receiver has this reserved name. Explicit
  // pointer operations and values copied out of self stay raw.
  const bool hiddenReceiver = t->kind == Kind::Pointer && implicit && owner &&
                              t->parts[0] == owner && v.local >= 0 &&
                              locals[v.local].name == "self";
  auto stored = t->kind == Kind::Pointer ? storedBorrow(v) : v.origin;
  auto origin = t->kind == Kind::Reference || stored.raw || hiddenReceiver ? stored : Borrow{};
  if (hiddenReceiver) origin.raw = false;
  ValueAt pointee{t->parts[0], nullptr, read(v, span, false), !t->readOnly, -1, true, v.temporaryBorrow, origin};
  pointee.indirectPlace = t->kind == Kind::Pointer;
  if (t->kind == Kind::Pointer && owner && owner->kind == Kind::Class &&
      v.origin.root >= 0 && v.origin.fields.size() == 1 &&
      locals[v.origin.root].name == "self" && locals[v.origin.root].borrowedParameter) {
    const auto index = v.origin.fields.front();
    auto field = std::ranges::find_if(owner->fields, [&](const auto &part) { return part.index == index; });
    if (field != owner->fields.end() && field->decl->readOnly && v.type == field->type)
      pointee.receiverPointerField = static_cast<int>(index);
  }
  return pointee;
}

ValueAt Body::borrow(ValueAt v, Type *t, Span span, bool materialize) {
  if (v.type == p.neverTy) return v;
  if (!p.scopedViewInput(t)) rejectViewEscape(v, span);
  auto *target = t->parts[0];
  auto accepts = [target](Type *source) {
    return source == target || (target->kind == Kind::Interface && source->kind == Kind::Class);
  };
  if (v.type != target) {
    if (v.type->kind == Kind::Box)
      fail(span, "borrowing a Box payload requires explicit dereference", "E230");
    if (v.type->kind == Kind::Pointer)
      fail(span, "borrowing a raw pointer's target requires explicit dereference in unsafe", "E240");
    if (v.type->kind == Kind::Reference)
      v = dereference(v, span);
    if (!accepts(v.type)) fail(span, "cannot borrow '" + v.type->name + "' as '" + t->name + "'", "E201");
  } else if (v.origin.raw && v.local >= 0 && !locals[v.local].reference) {
    if (!t->readOnly) setBindingOrigin(v.local, {});
    v.origin = {};
  }
  // A scoped closure carries the origin of its captures, not the lifetime
  // of the separate storage for its environment. A direct local holding
  // that environment already pins its captures; borrowing its entire slot
  // therefore needs to track the local, not the captured referents again.
  auto containsScopedClosure = [&](auto &&self, Type *type) -> bool {
    if (type->kind == Kind::Closure) return type->scopedBorrow;
    if (type->kind != Kind::Tuple && type->kind != Kind::Array &&
        type->kind != Kind::Optional && type->kind != Kind::Result) return false;
    return std::ranges::any_of(type->parts, [&](auto *part) { return self(self, part); });
  };
  if (v.origin.captures && !containsScopedClosure(containsScopedClosure, target))
    fail(span, "cannot borrow a projection through a scoped closure carrier", "E230");
  if (target->kind == Kind::Closure && target->scopedBorrow && !v.address && materialize && t->readOnly) {
    auto id = bind(" <borrowed closure>", v.type, false, read(v, span), span, temporaryScope);
    recordBorrow(id, v, span);
    v = {v.type, nullptr, locals[id].slot, false, id, true, true, bindingOrigin(id)};
  }
  if (containsScopedClosure(containsScopedClosure, target)) {
    const bool forwarding = scopedCallableInput(t) && v.local >= 0 && scopedCallableInput(locals[v.local].reference);
    if (v.local < 0 || (locals[v.local].reference && !forwarding) || locals[v.local].slot != v.address ||
        (scopedCallableInput(t) && !forwarding && locals[v.local].refCapture))
      fail(span, "a scoped closure environment can only be borrowed from its whole local binding", "E230");
    checkAccess(v, false, span);
    if (!forwarding) v.origin = {v.local};
  } else if (target->kind == Kind::Tuple && p.hasReference(target) && v.local >= 0 &&
             !locals[v.local].reference && locals[v.local].slot == v.address) {
    if (!t->readOnly)
      fail(span, "borrow individual scalar slots instead of mutably borrowing a reference-bearing tuple", "E230");
    // The local keeps the payload's referents live. Borrowing the entire
    // tuple additionally has to protect its physical slot.
    checkAccess(v, false, span);
    v.origin = {v.local};
  }
  if (v.local >= 0 && locals[v.local].type->kind == Kind::Tuple &&
      p.hasReference(locals[v.local].type) && v.address != locals[v.local].slot &&
      !p.hasReference(v.type) && (v.origin.root != v.local || v.origin.fields.empty()))
    fail(span, "cannot prove the storage of this reference-bearing tuple projection", "E230");
  if (!v.address) {
    if (t->parameterMode == ParameterMode::In && p.hasReference(v.type))
      fail(span, "bind the reference-bearing aggregate before borrowing it", "E230");
    if (!materialize || !t->readOnly)
      fail(span, "borrow requires an existing storage position", "E230");
    auto id = bind(" <borrowed argument " + std::to_string(locals.size()) + ">", v.type, true, read(v, span),
                   span, temporaryScope);
    v = {v.type, nullptr, locals[id].slot, true, id, true, true,
         v.origin.checkedView ? v.origin : Borrow{}};
  }
  requireInit(v, span);
  if (!t->readOnly && !v.writable) fail(span, "cannot borrow a read-only object mutably", "E230");
  if (!t->readOnly && t->parameterMode == ParameterMode::Mut) {
    const int owner = v.origin.root >= 0 ? v.origin.root : v.local;
    if (!v.origin.independentHeap) exposeBorrowContents(owner);
  }
  if (v.origin.root < 0) v.origin.root = v.local;
  if (v.origin.root >= 0 && locals[v.origin.root].refCapture && !locals[v.origin.root].reference &&
      locals[v.origin.root].deferOuter < 0 && !unsafeDepth)
    fail(span, "safe reference cannot be derived from an untracked closure capture", "E230");
  // An explicit dereference supplies existing storage even if its owner
  // is opaque. That is distinct from a temporary materialized for in.
  const bool existingIndirectPlace = v.indirectPlace || v.origin.raw;
  const bool packageSlot = t->parameterMode != ParameterMode::Value &&
                           isa_and_nonnull<GlobalVariable>(v.address);
  checkAccess(v, !t->readOnly, span);
  v.origin.raw = false;
  if (ordinaryBorrowPosition) trackSubposition(v.origin);
  if (v.origin.root < 0 && v.origin.untrackedSliceElement && t->parameterMode != ParameterMode::Value) {
    // An unknown slice payload is not a materialized argument. Ordinary
    // argument passing preserves the caller's lifetime contract; explicitly
    // checked storage still cannot escape on the strength of this origin.
    if (!ordinaryBorrowPosition) v.temporaryBorrow = true;
  } else if (packageSlot) {
    // A whole package binding is an existing place with static storage,
    // not an opaque pointer or a full-expression materialization.
  } else if (v.origin.root < 0 && ordinaryBorrowPosition && t->parameterMode != ParameterMode::Value) {
    v.temporaryBorrow |= !existingIndirectPlace;
  } else if (v.origin.root < 0 && explicitBorrowDepth) {
    if (!unsafeDepth || t->parameterMode == ParameterMode::Value)
      fail(span, "cannot prove the lifetime of the reference source", "E230");
    v.temporaryBorrow = true;
  } else if (v.origin.root < 0 && !existingIndirectPlace && !unsafeDepth)
    fail(span, "cannot prove the lifetime of the reference source", "E230");
  auto *address = v.address;
  if (target != v.type) {
    auto *table = p.interfaceTable(v.type, target, span);
    auto *view = ir.CreateInsertValue(PoisonValue::get(t->ir), address, 0);
    address = ir.CreateInsertValue(view, table, 1);
  }
  return {t, address, nullptr, false, -1, false, v.temporaryBorrow, v.origin};
}

void Body::validateScopedCallArgument(const Ast &arg, Type *parameter) {
  if (arg->kind != NodeKind::Name || scopedCallableInput(parameter)) return;
  const int local = findLocal(arg->text);
  if (local >= 0 && scopedCallableInput(locals[local].reference))
    (void)name(arg); // Use the same invalid-alias diagnostic as other value uses.
}

ValueAt Body::borrowExpression(const Ast &n, Type *t) {
  llvm::SaveAndRestore guard(explicitBorrowDepth, explicitBorrowDepth + 1);
  return borrow(expression(n), t, n->span, false);
}

ValueAt Body::argument(const Ast &syntax, Type *t, ParameterMode passing, ValueAt *comparisonMiddle) {
  if (passing == ParameterMode::Value) passing = t->parameterMode;
  if (!argumentModeMatches(syntax, passing)) rejectArgumentMode(syntax);
  const auto &n = argumentExpression(syntax);
  validateScopedCallArgument(n, t);
  p.verifyValueParameter(t, passing, n->span);
  auto keep = [&](ValueAt value) {
    if (comparisonMiddle && value.type != p.neverTy) {
      // Capture this operand before call-only argument adaptations or the
      // construction of a Value parameter's independent copy. A forwarded
      // in parameter already carries a hidden reference; retain its place.
      if (passing == ParameterMode::In && value.type->kind == Kind::Reference &&
          !scopedCallableInput(t))
        value = dereference(value, n->span);
      if (!value.borrowed && (value.type->kind == Kind::Class || p.drops(value.type)))
        value = keepOperatorOperand(value, n->span);
      *comparisonMiddle = value;
    }
    return value;
  };
  auto evaluate = [&](Type *expected) { return keep(expression(n, expected)); };
  if (scopedCallableInput(t)) {
    if (deferredCleanup)
      fail(n->span, "a scoped callable cannot be borrowed through a deferred block", "E230");
    if (t->readOnly && n->kind == NodeKind::Lambda)
      return borrow(evaluate(t->parts[0]), t, n->span, true);
    if (n->kind != NodeKind::Name || findLocal(n->text) < 0)
      fail(n->span, "a scoped callable argument must name its whole local environment", "E230");
    auto callable = name(n, true);
    if (callable.type != t->parts[0])
      fail(n->span, "a scoped callable argument must match the borrowed environment type", "E201");
    return borrow(keep(callable), t, n->span, false);
  }
  if (owningParameterMode(passing)) {
    auto v = evaluate(t);
    if (v.type != p.neverTy && v.borrowed) {
      if (passing == ParameterMode::Move)
        fail(n->span, "move parameter requires 'move object' or an owning temporary", "E230");
      if (!p.copyable(v.type))
        fail(n->span, "owned parameter requires 'move object' or an owning temporary for non-Copyable arguments", "E230");
      // Copyable named positions stay borrowed until read() constructs the
      // independent parameter value. Do not clear their initialization state.
    }
    return v;
  }
  if (t->kind != Kind::Reference) {
    auto v = evaluate(t);
    if (t->kind == Kind::Pointer) {
      auto origin = storedBorrow(v);
      if (origin.raw) {
        auto pointee = v;
        pointee.local = -1;
        pointee.origin = std::move(origin);
        checkAccess(pointee, !t->readOnly, n->span);
        if (!t->readOnly) invalidateOwnedAddresses(pointee);
      }
    }
    return v;
  }
  if (t->parameterMode != ParameterMode::Value) {
    auto *target = t->parts[0];
    if (n->kind == NodeKind::Move)
      fail(n->span, "a borrow parameter does not consume its argument", "E230");
    llvm::SaveAndRestore guard(explicitBorrowDepth, explicitBorrowDepth + 1);
    auto *hinted = referenceHint(n);
    const bool useTargetContext = target->kind == Kind::Int || target->kind == Kind::Float ||
                                  (target->kind == Kind::Optional && n->kind == NodeKind::Null) ||
                                  (target->kind == Kind::Function && n->kind == NodeKind::Lambda) ||
                                  (n->kind == NodeKind::Fields && n->children.size() == n->names.size()) ||
                                  (n->kind == NodeKind::Block && n->text == "{}");
    auto *context = hinted && hinted->kind == Kind::Reference ? hinted
                    : !hinted && useTargetContext ? target : nullptr;
    const bool scopedView = p.scopedViewInput(t);
    const bool ordinary = !scopedView;
    llvm::SaveAndRestore borrowing(ordinaryBorrowPosition, ordinary);
    llvm::SaveAndRestore positions(positionContext, ordinary || positionContext);
    if (scopedView && target == p.viewTy && n->kind == NodeKind::Text) context = target;
    llvm::SaveAndRestore access(writablePath, t->parameterMode == ParameterMode::Mut
                                                ? static_cast<const Node *>(n.get()) : nullptr);
    auto value = evaluate(context);
    if (value.type != p.neverTy && t->parameterMode == ParameterMode::Mut &&
        value.temporaryBorrow && !value.origin.untrackedSliceElement)
      fail(n->span, "mut requires a writable position that is not a temporary object", "E230");
    if (scopedView && p.canAdaptViewInput(value.type, target)) {
      if (value.type->kind == Kind::Reference) value = dereference(value, n->span);
      if (value.type == p.textTy) {
        if (!value.address) {
          auto local = bind(" <scoped text argument " + std::to_string(locals.size()) + ">",
                            value.type, false, read(value, n->span), n->span, temporaryScope);
          value = {value.type, nullptr, locals[local].slot, false, local, true, true};
        }
        value = trackView({target, textView(value, n->span), nullptr, false, -1, false,
                           value.temporaryBorrow, viewOrigin(value, true, true)}, n->span);
      } else {
        value = coerce(value, target, n->span);
      }
    }
    // Qualification and interface adaptation create a new pointer value,
    // not a new type for the caller's slot. Only in can borrow that temporary.
    if (t->parameterMode == ParameterMode::In) {
      auto *source = value.type->kind == Kind::Reference ? value.type->parts[0] : value.type;
      if (p.canNarrowAddressPermission(source, target) ||
          p.canAdaptInterfacePointer(source, target, n->span)) {
        if (value.type->kind == Kind::Reference) value = dereference(value, n->span);
        value = coerce(value, target, n->span);
      }
    }
    if (value.type != p.neverTy && value.type != target &&
        (value.type->kind != Kind::Reference || value.type->parts[0] != target))
      fail(n->span, "borrow argument requires '" + target->name + "'; dereference pointers and Box explicitly",
           "E201");
    return borrow(value, t, n->span, t->parameterMode == ParameterMode::In);
  }
  return evaluate(t);
}

ValueAt Body::placedValueArgument(const Ast &syntax, Type *t, DeferRegistration *defer,
                                  ValueAt *comparisonMiddle) {
  const auto &n = argumentExpression(syntax);
  if (defer && generatorItem) defer->requiresFixedFrame = true;
  auto *destination = slot(t, "argument.destination");
  auto *storage = comparisonMiddle ? slot(t, "compare.middle") : destination;
  LocalConstruction placement{n.get(), t, nullptr, storage};
  // This argument must not take the original middle object's ownership.
  // Existing storage can be kept; only rvalues need the retained slot.
  placement.preferExisting = comparisonMiddle != nullptr;
  llvm::SaveAndRestore target(localConstruction, &placement);
  auto value = argument(syntax, t, ParameterMode::Value, comparisonMiddle);
  if (!live()) return value;
  if (comparisonMiddle) {
    LocalConstruction copy{n.get(), t, nullptr, destination};
    return copyIntoPlacement(value, copy, n->span);
  }
  if (placement.address == destination) return value;
  fail(n->span, "immovable Value argument requires an existing source or direct construction", "E290");
}

ValueAt Body::copyIntoPlacement(ValueAt value, LocalConstruction &placement, Span span) {
  requireInit(value, span);
  checkAccess(value, false, span);
  noteReceiverPointerRead(value);
  auto *t = value.type;
  auto *destination = placement.destination ? placement.destination : slot(t, "copy.destination");
  if (p.customCopy(t))
    ir.CreateCall(p.copyGlue(t, span), {value.address, destination});
  else
    ir.CreateStore(ir.CreateLoad(p.storage(t), value.address), destination);
  placement.address = destination;
  value.origin = storedBorrow(value);
  value.address = destination;
  value.local = -1;
  value.writable = false;
  value.borrowed = false;
  value.constructedInPlace = true;
  return value;
}

std::string bindingType(Type *type, const Source *source) {
  auto arguments = [&](const auto &parts) {
    std::string list;
    for (auto *part : parts) {
      if (!list.empty()) list += ", ";
      list += bindingType(part, source);
    }
    return list;
  };
  switch (type->kind) {
  case Kind::Tuple: return "(" + arguments(type->parts) + (type->parts.size() == 1 ? ",)" : ")");
  case Kind::Array: return "[" + std::to_string(type->count) + "]" + bindingType(type->parts[0], source);
  case Kind::Optional: return "?" + bindingType(type->parts[0], source);
  case Kind::Result: return "!" + bindingType(type->parts[0], source);
  case Kind::Box:
    return "^" + bindingType(type->parts[0], source);
  case Kind::Function: {
    auto parameters = llvm::ArrayRef(type->parts).drop_back();
    std::string list;
    for (unsigned i = 0; i < parameters.size(); ++i) {
      if (i) list += ", ";
      if (callableParameterMode(type, i) == ParameterMode::Move) list += "move ";
      if (callableParameterMode(type, i) == ParameterMode::Owned) list += "owned ";
      list += bindingType(parameters[i], source);
    }
    return std::string(type->unsafeCallable ? "unsafe " : "") +
           (type->cAbi ? "extern \"C\" func(" : "func(") + list + ") " +
           bindingType(type->parts.back(), source);
  }
  case Kind::Pointer:
    return std::string(type->readOnly ? "*const " : "*") + bindingType(type->parts[0], source);
  case Kind::Reference:
    return std::string(type->parameterMode == ParameterMode::In ? "in "
                       : type->parameterMode == ParameterMode::Mut ? "mut "
                       : type->readOnly ? "ref "
                                        : "ref# ") +
           bindingType(type->parts[0], source);
  case Kind::Slice:
    return std::string(type->readOnly ? "[]const " : "[]") + bindingType(type->parts[0], source);
  case Kind::Class: case Kind::Interface: case Kind::Enum:
    if (!type->comptimeArguments.empty()) return type->name;
    if (type->def.decl) {
      auto name = type->def.file->span.source == source || type->def.file->package.empty()
                      ? type->def.decl->name : type->def.file->package + "." + type->def.decl->name;
      if (!type->parts.empty()) name += "<" + arguments(type->parts) + ">";
      return name;
    }
    [[fallthrough]];
  default: return type->name;
  }
}

void Body::indexSymbol(Span occurrence, Span declaration, bool definition) {
  auto *hints = p.options.editorHints;
  if (hints && hints->symbols && (!hints->workspace || !lexicalFile().standard || (occurrence.source && occurrence.source->path == hints->source)))
    hints->index(occurrence, declaration, definition);
}

void Body::indexField(Span occurrence, Type *type, const Decl &field) {
  if (auto *hints = p.options.editorHints; hints && hints->workspace && !type->def.file->standard)
    indexSymbol(occurrence, field.nameSpan);
}

void Body::indexLocal(int id, Span declaration) {
  if (locals[id].name.starts_with(" ")) return;
  locals[id].declaration = declaration;
  indexSymbol(declaration, declaration, true);
}

void Body::hintBinding(Span span, Type *type, EditorHints::BindingKind kind) {
  auto *hints = p.options.editorHints;
  if (hints && !hints->symbols && !hints->callableContexts && span.source && span.source->path == hints->source)
    hints->bindings.push_back({span.begin, span.end, bindingType(type, span.source), kind});
}

bool Body::carriesBorrow(Type *t) {
  if (p.hasReference(t) || t == p.viewTy || t->kind == Kind::Pointer || t->kind == Kind::Slice)
    return true;
  if (t->kind == Kind::Result || t->kind == Kind::Optional || t->kind == Kind::Tuple ||
      t->kind == Kind::Array)
    return std::ranges::any_of(t->parts, [&](auto *part) { return carriesBorrow(part); });
  if (t->kind == Kind::Enum)
    return std::ranges::any_of(t->variants, [&](const auto &variant) {
      return std::ranges::any_of(variant.fields, [&](auto *part) { return carriesBorrow(part); });
    });
  return false;
}

void Body::rejectTemporaryBorrow(ValueAt value, Span span) {
  if (!value.temporaryBorrow || (!carriesBorrow(value.type) && !value.origin.elements)) return;
  if (value.origin.untrackedSliceElement)
    fail(span, "borrow from an untracked slice element cannot escape this call", "E230");
  fail(span, "borrow from a temporary cannot escape this expression; bind the owner first", "E230");
}

void Body::setAlive(int i, bool alive) {
  initialized[i] = alive;
  registerDrop(i, alive);
  if (locals[i].captureFlag) ir.CreateStore(ir.getInt1(alive), locals[i].captureFlag);
  if (locals[i].debug) debugValue(i, alive);
}

void Body::registerDrop(int i, bool alive) {
  const auto &local = locals[i];
  if (!local.order) return;
  Value *rank = ir.getInt32(0);
  if (!alive) rank = ir.CreateLoad(ir.getInt32Ty(), local.order);
  Value *highest = ir.getInt32(0);
  for (auto j : scopes[local.scope]) {
    auto *other = locals[j].order;
    if (j == i || !other) continue;
    auto *n = ir.CreateLoad(ir.getInt32Ty(), other);
    if (alive)
      highest = ir.CreateSelect(ir.CreateICmpUGT(n, highest), n, highest);
    else {
      auto *younger = ir.CreateAnd(ir.CreateICmpNE(rank, ir.getInt32(0)), ir.CreateICmpUGT(n, rank));
      ir.CreateStore(ir.CreateSub(n, ir.CreateZExt(younger, ir.getInt32Ty())), other);
    }
  }
  ir.CreateStore(alive ? ir.CreateAdd(highest, ir.getInt32(1)) : ir.getInt32(0), local.order);
}

void Body::merge(const std::vector<BindingStates> &states, std::size_t size) {
  initialized.assign(locals.size(), false);
  if (states.empty()) return;
  for (std::size_t i = 0; i < locals.size(); ++i) {
    if (locals[i].allocationIdentity) {
      if (std::ranges::all_of(states, [&](const auto &s) {
            return i < s.size() && s[i].life == BindingState::Life::Invalidated;
          }))
        initialized[i].life = BindingState::Life::Invalidated;
      continue;
    }
    if (locals[i].storageOwner >= 0) {
      // An edge that never acquired an address cannot have invalidated it.
      if (std::ranges::all_of(states, [&](const auto &s) {
            return i < s.size() && s[i].life == BindingState::Life::Invalidated;
          }))
        initialized[i].life = BindingState::Life::Invalidated;
      else if (std::ranges::any_of(states, [&](const auto &s) {
                 return i < s.size() && s[i].mayHaveBeenInvalidated();
               }))
        initialized[i].life = BindingState::Life::MaybeInvalidated;
      else
        initialized[i] = std::ranges::any_of(states, [&](const auto &s) {
          return i < s.size() && static_cast<bool>(s[i]);
        });
      continue;
    }
    if (i >= size) continue;
    if (std::ranges::all_of(states, [&](const auto &s) { return i < s.size() && s[i].ended(); }))
      initialized[i].life = BindingState::Life::Ended;
    else if (std::ranges::any_of(states, [&](const auto &s) { return i < s.size() && s[i].mayHaveEnded(); }))
      initialized[i].life = BindingState::Life::MaybeEnded;
    else if (std::ranges::all_of(states, [&](const auto &s) { return i < s.size() && s[i]; }))
      initialized[i].life = BindingState::Life::Alive;
    else if (std::ranges::any_of(states, [&](const auto &s) {
               return i < s.size() && (s[i] || s[i].life == BindingState::Life::MaybeInitialized);
             }))
      initialized[i].life = BindingState::Life::MaybeInitialized;
    if (initialized[i] && tracksAddressPayload(i)) {
      const auto &first = states.front()[i].addressPayload;
      if (std::ranges::all_of(states, [&](const auto &state) { return state[i].addressPayload == first; })) {
        initialized[i].addressPayload = first;
      } else {
        Borrow combined;
        bool hasValue = false;
        for (const auto &state : states)
          mergeValueBorrow(combined, hasValue,
                           {locals[i].type, nullptr, nullptr, false, -1, false, false,
                            state[i].addressPayload ? *state[i].addressPayload : Borrow{}}, {}, &state);
        setBindingOrigin(i, std::move(combined));
      }
    }
    if (initialized[i] && i < states.front().size() && states.front()[i].ownedAllocations) {
      const auto &owned = states.front()[i].ownedAllocations;
      if (std::ranges::all_of(states, [&](const auto &s) {
            const auto &other = s[i].ownedAllocations;
            return other == owned || (other && *other == *owned);
          }))
        initialized[i].ownedAllocations = owned;
    }
  }
}

Value *Body::allocateAligned(Value *alignment, Value *bytes) {
  auto *size = p.sizeTy->ir;
  auto *signature = FunctionType::get(ir.getPtrTy(), {size, size}, false);
  if (p.hostedWindows64()) {
    auto allocate = p.module->getOrInsertFunction("_aligned_malloc", signature);
    return ir.CreateCall(allocate, {bytes, alignment});
  }
  auto allocate = p.module->getOrInsertFunction("aligned_alloc", signature);
  return ir.CreateCall(allocate, {alignment, bytes});
}

void Body::freeAllocation(Value *address, bool aligned) {
  auto *ptr = PointerType::getUnqual(p.context);
  auto name = aligned && p.hostedWindows64() ? "_aligned_free" : "free";
  auto free = p.module->getOrInsertFunction(name, FunctionType::get(ir.getVoidTy(), {ptr}, false));
  ir.CreateCall(free, {address});
}

void Body::releaseBox(Value *address, Value *context) {
  auto *callback = ir.CreateExtractValue(context, 2);
  auto *custom = block("box.release.custom"), *fallback = block("box.release.default"),
       *end = block("box.release.done");
  ir.CreateCondBr(ir.CreateIsNotNull(callback), custom, fallback);
  ir.SetInsertPoint(custom);
  auto *pointer = PointerType::getUnqual(p.context);
  auto *signature = FunctionType::get(ir.getVoidTy(), {pointer, pointer, pointer}, false);
  ir.CreateCall(signature, callback,
                {ir.CreateExtractValue(context, 0), ir.CreateExtractValue(context, 1), address})->setDoesNotThrow();
  ir.CreateBr(end);
  ir.SetInsertPoint(fallback);
  if (p.heapAvailable()) {
    freeAllocation(address, true);
    ir.CreateBr(end);
  } else {
    ir.CreateCall(Intrinsic::getOrInsertDeclaration(p.module.get(), Intrinsic::trap));
    ir.CreateUnreachable();
  }
  ir.SetInsertPoint(end);
}

void Body::drop(Type *t, Value *address) {
  p.ensureSized(t, {});
  if (p.drops(t)) ir.CreateCall(p.dropGlue(t), {address});
}

void Body::emitDrop(Type *t, Value *address) {
  if (t->kind == Kind::Generator) {
    ir.CreateCall(t->generatorResume, {address, ir.getTrue()});
  } else if (t->kind == Kind::Text) {
    auto *data = ir.CreateLoad(t->ir, address);
    auto *owner = ir.CreateExtractValue(data, 2);
    auto *release = block("text.release"), *last = block("text.last"), *end = block("text.done");
    ir.CreateCondBr(ir.CreateIsNotNull(owner), release, end);
    ir.SetInsertPoint(release);
    auto *one = ConstantInt::get(p.sizeTy->ir, 1);
    auto *previous = ir.CreateAtomicRMW(AtomicRMWInst::Sub, owner, one,
                                        p.module->getDataLayout().getABITypeAlign(p.sizeTy->ir),
                                        AtomicOrdering::AcquireRelease);
    ir.CreateCondBr(ir.CreateICmpEQ(previous, one), last, end);
    ir.SetInsertPoint(last);
    freeAllocation(owner, false);
    ir.CreateBr(end);
    ir.SetInsertPoint(end);
  } else if (t->kind == Kind::Box || t->kind == Kind::Allocation) {
    auto *value = ir.CreateLoad(t->ir, address);
    auto *pointer = ir.CreateExtractValue(value, 0);
    if (t->kind == Kind::Box) drop(t->parts[0], pointer);
    releaseBox(pointer, ir.CreateExtractValue(value, 1));
  } else if (t->kind == Kind::PatternRemainder) {
    auto *subject = ir.CreateLoad(PointerType::getUnqual(p.context), ir.CreateStructGEP(t->ir, address, 0));
    auto *pattern = ir.CreateLoad(ir.getInt32Ty(), ir.CreateStructGEP(t->ir, address, 1));
    auto *end = block("drop.match.end");
    auto *dispatch = ir.CreateSwitch(pattern, end, t->patterns.size());
    for (unsigned i = 0; i < t->patterns.size(); ++i) {
      auto *selected = block("drop.match");
      dispatch->addCase(ir.getInt32(i), selected);
      ir.SetInsertPoint(selected);
      dropRemainder(t->parts[0], subject, t->patterns[i]);
      ir.CreateBr(end);
    }
    ir.SetInsertPoint(end);
  } else if (t->kind == Kind::Closure) {
    for (auto c = t->captures.rbegin(); c != t->captures.rend(); ++c) {
      if (c->reference || !p.drops(c->type)) continue;
      auto *dispose = block("drop.capture"), *next = block("drop.capture.next");
      auto *flag = ir.CreateStructGEP(t->ir, address, c->index + 1);
      ir.CreateCondBr(ir.CreateLoad(p.boolTy->ir, flag), dispose, next);
      ir.SetInsertPoint(dispose);
      drop(c->type, ir.CreateStructGEP(t->ir, address, c->index));
      ir.CreateBr(next);
      ir.SetInsertPoint(next);
    }
  } else if (t->kind == Kind::Class) {
    auto methods = p.methods(t, "deinit", false);
    if (!methods.empty()) {
      auto &f = p.function(methods.front(), p.classTypes(t), t);
      p.lower(f, evaluating);
      ir.CreateCall(f.ir, {address});
    }
    for (auto f = t->fields.rbegin(); f != t->fields.rend(); ++f)
      if (p.drops(f->type)) drop(f->type, ir.CreateStructGEP(t->ir, address, f->index));
  } else if (t->kind == Kind::Tuple) {
    for (unsigned i = t->parts.size(); i-- > 0;)
      if (p.drops(t->parts[i])) drop(t->parts[i], ir.CreateStructGEP(t->ir, address, i));
  } else if (t->kind == Kind::Optional || t->kind == Kind::Result) {
    auto *active = block("drop.payload"), *end = block("drop.done");
    auto *tagTy = t->kind == Kind::Optional ? p.boolTy->ir : p.errorTy->ir;
    auto *tag = ir.CreateLoad(tagTy, ir.CreateStructGEP(t->ir, address, 0));
    ir.CreateCondBr(t->kind == Kind::Optional ? tag : ir.CreateICmpEQ(tag, ir.getInt32(0)), active, end);
    ir.SetInsertPoint(active);
    drop(t->parts[0], ir.CreateStructGEP(t->ir, address, 1));
    ir.CreateBr(end);
    ir.SetInsertPoint(end);
  } else if (t->kind == Kind::Enum) {
    auto *end = block("drop.enum.done");
    auto *tag = ir.CreateLoad(ir.getIntNTy(t->bits), ir.CreateStructGEP(t->ir, address, 0));
    auto *dispatch = ir.CreateSwitch(tag, end, t->variants.size());
    for (const auto &v : t->variants) {
      if (!std::ranges::any_of(v.fields, [&](auto *f) { return p.drops(f); })) continue;
      auto *active = block("drop.variant");
      dispatch->addCase(ConstantInt::get(p.context, v.tag), active);
      ir.SetInsertPoint(active);
      for (unsigned i = v.fields.size(); i-- > 0;)
        if (p.drops(v.fields[i])) drop(v.fields[i], ir.CreateStructGEP(t->ir, address, v.offset + i));
      ir.CreateBr(end);
    }
    ir.SetInsertPoint(end);
  } else if (t->kind == Kind::Array && t->count) {
    auto *start = ir.GetInsertBlock();
    auto *body = block("drop.array"), *end = block("drop.array.done");
    ir.CreateBr(body);
    ir.SetInsertPoint(body);
    auto *index = ir.CreatePHI(p.sizeTy->ir, 2);
    index->addIncoming(ConstantInt::get(p.sizeTy->ir, t->count), start);
    auto *next = ir.CreateSub(index, ConstantInt::get(p.sizeTy->ir, 1));
    drop(t->parts[0], ir.CreateInBoundsGEP(t->ir, address, {ir.getInt32(0), next}));
    index->addIncoming(next, ir.GetInsertBlock());
    ir.CreateCondBr(ir.CreateICmpEQ(next, ConstantInt::get(p.sizeTy->ir, 0)), end, body);
    ir.SetInsertPoint(end);
  }
}

void Body::dropLocal(int i) {
  endOwnedAllocations(i);
  const auto &l = locals[i];
  if (!l.order && !l.captureFlag) return;
  auto *run = block("drop.local"), *end = block("drop.next");
  auto *active = l.order ? ir.CreateICmpNE(ir.CreateLoad(ir.getInt32Ty(), l.order), ir.getInt32(0))
                         : ir.CreateLoad(p.boolTy->ir, l.captureFlag);
  ir.CreateCondBr(active, run, end);
  ir.SetInsertPoint(run);
  registerDrop(i, false);
  if (l.captureFlag) ir.CreateStore(ir.getFalse(), l.captureFlag);
  emitCleanup(i);
  ir.CreateBr(end);
  ir.SetInsertPoint(end);
}

void Body::emitCleanup(int i) {
  const auto &local = locals[i];
  if (!local.deferredCall) {
    // A suspended owned pattern stores its selector. Reconstruct the
    // subject address only after the cleanup flag has been cleared.
    if (local.patternSubject)
      ir.CreateStore(local.patternSubject, ir.CreateStructGEP(local.type->ir, local.slot, 0));
    if (i == consumedSelf && !consumedFields.empty()) {
      for (auto field = consumedFields.rbegin(); field != consumedFields.rend(); ++field) {
        if (!field->alive) continue;
        auto *dispose = block("drop.receiver.field"), *next = block("drop.receiver.next");
        ir.CreateCondBr(ir.CreateLoad(ir.getInt1Ty(), field->alive), dispose, next);
        ir.SetInsertPoint(dispose);
        const auto &member = locals[field->local];
        drop(member.type, member.slot);
        ir.CreateBr(next);
        ir.SetInsertPoint(next);
      }
    } else {
      drop(local.type, local.slot);
    }
    return;
  }

  const auto &action = deferredCalls[*local.deferredCall];
  auto previousLocation = ir.getCurrentDebugLocation();
  setDebug(action.span);
  std::vector<Value *> arguments;
  for (auto [type, address, relative] : action.arguments) {
    auto *saved = ir.CreateLoad(type, address);
    arguments.push_back(relative ? ir.CreateGEP(ir.getInt8Ty(), fn->getArg(0), saved) : saved);
  }
  auto *callee = action.callee;
  if (auto *address = dyn_cast<AllocaInst>(callee))
    callee = ir.CreateLoad(address->getAllocatedType(), address);
  auto *called = ir.CreateCall(action.signature, callee, arguments);
  called->setCallingConv(action.convention);
  called->setAttributes(action.attributes);
  ir.SetCurrentDebugLocation(previousLocation);
}

void Body::registerDefer(CallInst *call, Span span, DeferRegistration &registration) {
  auto capture = [&](Value *value, std::string_view name) {
    auto *saved = rawSlot(value->getType(), name);
    ir.CreateStore(value, saved);
    return saved;
  };
  auto *callee = call->getCalledOperand();
  if (!isa<Function>(callee)) callee = capture(callee, "defer.callee");
  DeferredCall action{call->getFunctionType(), call->getAttributes(), call->getCallingConv(), span, callee, {},
                      registration.requiresFixedFrame};
  for (auto &argument : call->args()) {
    auto *value = argument.get();
    bool relative = false;
    if (generatorItem && value->getType()->isPointerTy()) {
      auto *root = getUnderlyingObject(value, 0);
      relative = isa<AllocaInst>(root);
      if (relative)
        value = ir.CreatePtrDiff(ir.getInt8Ty(), value, fn->getArg(0));
      else if (!isa<Constant>(root))
        fail(span, "deferred generator borrow requires a relocatable frame slot or static address", "E230");
    }
    action.arguments.push_back({value->getType(), capture(value, "defer.argument"), relative});
  }
  call->eraseFromParent();

  auto id = static_cast<int>(locals.size());
  locals.push_back({" <deferred call>", p.voidTy, nullptr, cleanupOrder(), nullptr, false, registration.scope, false});
  locals.back().deferredCall = deferredCalls.size();
  deferredCalls.push_back(std::move(action));
  scopes[registration.scope].push_back(id);
  initialized.push_back(false);
  setAlive(id, true);
  registration.completed = true;
}

void Body::holdDeferCapture(int id, bool write, Span span, std::size_t scope) {
  const auto &source = locals[id];
  const bool self = source.name == "self" && owner && source.type->kind == Kind::Pointer;
  if (self && constructing && constructed.size() < owner->fields.size())
    fail(span, "deferred cleanup cannot capture partially initialized self", "E230");
  ValueAt value{source.type, nullptr, source.slot, source.writable, id, true, false, source.origin,
                source.noBorrowPayload};
  requireInit(value, span);
  if (!self && !source.reference) {
    if (source.type->kind == Kind::Closure && value.origin.captures) {
      value.origin.via = id; // The retained environment owns these capture loans.
      checkAccess(value, false, span);
    }
    validateDeferredBorrow(value, span, scope, source.type->kind == Kind::Closure);
  }
  if (source.reference) {
    value.origin.via = id;
    value.origin.raw = false;
  } else {
    // Capture the storage, not the current value. Keep the storage locked
    // until cleanup, in addition to any underlying loans the local owns.
    value.origin = {id};
  }
  ValueAt loan{p.reference(source.type, !write), source.slot, nullptr, false, -1, false,
               false, value.origin};
  validateDeferredBorrow(loan, span, scope);
  locals[pinBorrow(loan, span, scope)].deferredLoan = true;
}

void Body::registerDeferBlock(const Ast &syntax, Span span, DeferRegistration &registration) {
  std::set<std::string_view> seen;
  std::vector<int> captures, constants;
  std::vector<std::string> captureNames;
  std::vector<llvm::Type *> parameters;
  auto addVisible = [&](std::string_view name, int id) {
    const auto &local = locals[id];
    if (name.starts_with(' ') || !seen.insert(name).second) return;
    if (local.constant)
      constants.push_back(id);
    else if (local.slot) {
      captures.push_back(id);
      captureNames.emplace_back(name);
      parameters.push_back(local.slot->getType());
    }
  };
  for (std::size_t depth = scopes.size(); depth > firstVisibleScope; --depth) {
    for (auto id : llvm::reverse(scopes[depth - 1])) addVisible(locals[id].name, id);
    for (const auto &alias : llvm::reverse(packAliases))
      if (alias.scope == depth - 1) addVisible(alias.name, alias.local);
  }
  auto name = "vqr.defer." + std::to_string(p.lambdaCount++);
  auto *function = Function::Create(FunctionType::get(p.voidTy->ir, parameters, false),
                                    GlobalValue::InternalLinkage, name, *p.module);
  function->setDoesNotThrow();
  Body cleanup(p, lexicalFile(), function, p.voidTy, generics, false, owner);
  cleanup.functionName = functionName + " (defer)";
  cleanup.deferredCleanup = true;
  cleanup.unsafeDepth = unsafeDepth;
  for (auto id : constants) {
    const auto &original = locals[id];
    cleanup.bindConstant(original.name, original.type, original.constant, original.declaration);
  }
  for (unsigned i = 0; i < captures.size(); ++i) {
    auto outer = captures[i];
    const auto &original = locals[outer];
    auto local = static_cast<int>(cleanup.locals.size());
    cleanup.locals.push_back({captureNames[i], original.type, function->getArg(i), nullptr, nullptr, true,
                              0, original.writable});
    auto &captured = cleanup.locals.back();
    captured.reference = original.reference;
    captured.origin = {local};
    captured.declaration = original.declaration;
    captured.noBorrowPayload = original.noBorrowPayload;
    captured.deferOuter = outer;
    cleanup.initialized.push_back(initialized[outer]);
    cleanup.scopes.front().push_back(local);
  }
  cleanup.statement(syntax);
  if (cleanup.live()) cleanup.emitReturn(cleanup.voidValue(), syntax->span);

  // Lexical names are resolved normally during lowering, including shadowing
  // and implicit methods. Only actual uses reserve a loan or pass an address.
  std::vector<Value *> arguments;
  std::vector<unsigned> used;
  std::set<int> held;
  parameters.clear();
  for (unsigned i = 0; i < captures.size(); ++i) {
    auto id = captures[i];
    auto access = cleanup.deferredCaptureWrites.find(id);
    if (access == cleanup.deferredCaptureWrites.end() && function->getArg(i)->use_empty()) continue;
    auto *address = locals[id].slot;
    // Nested expanded loops may expose two lexical names for one slot.
    // Reserve the actual storage once, using the combined access mode.
    if (held.insert(id).second)
      holdDeferCapture(id, access != cleanup.deferredCaptureWrites.end() && access->second,
                       span, registration.scope);
    arguments.push_back(address);
    parameters.push_back(address->getType());
    used.push_back(i);
  }
  if (used.size() != captures.size()) {
    auto *compact = Function::Create(FunctionType::get(p.voidTy->ir, parameters, false),
                                     GlobalValue::InternalLinkage, name + ".captured", *p.module);
    compact->setDoesNotThrow();
    for (unsigned i = 0; i < used.size(); ++i)
      function->getArg(used[i])->replaceAllUsesWith(compact->getArg(i));
    compact->splice(compact->begin(), function);
    function->eraseFromParent();
    function = compact;
  }
  auto *call = ir.CreateCall(function, arguments);
  call->setAttributes(function->getAttributes());
  registerDefer(call, span, registration);
}

bool Body::hasStaticReadonlyView(ValueAt value) const {
  if (!p.readonlyView(value.type) || value.origin.checkedView) return false;
  if (value.local >= 0 && value.address == locals[value.local].slot &&
      locals[value.local].staticReadonlyView)
    return true;
  auto *descriptor = dyn_cast_or_null<Constant>(value.value);
  if (!descriptor) {
    // A global descriptor may be reassigned even though its initializer
    // points at a literal. Only the complete, immutable slot is a proof.
    auto *global = dyn_cast_or_null<GlobalVariable>(value.address);
    if (!global || !global->isConstant() || !global->hasDefinitiveInitializer())
      return false;
    descriptor = global->getInitializer();
  }
  auto *data = descriptor->getAggregateElement(0u);
  auto *length = dyn_cast_or_null<ConstantInt>(descriptor->getAggregateElement(1u));
  if (!length || !data || isa<UndefValue>(data)) return false;
  if (isa<ConstantPointerNull>(data)) return length->isZero();
  auto *backing = dyn_cast<GlobalVariable>(getUnderlyingObject(data, 0));
  return backing && backing->isConstant() && backing->hasDefinitiveInitializer();
}

void Body::validateDeferredBorrow(ValueAt value, Span span, std::size_t scope, bool closureEnvironment) {
  // Value captures save the descriptor, not a borrow of its slot.
  // Prove the backing storage independently; a static leaf cannot justify
  // retaining arbitrary pointer or view fields elsewhere in an aggregate.
  if (hasStaticReadonlyView(value)) return;
  if (p.scopedViewInput(value.type)) {
    // For in, both the descriptor slot and its bytes must survive. A
    // literal's bytes may be static while its materialized slot is not.
    const ValueAt descriptor{value.type->parts[0], nullptr, value.value, false, value.origin.root,
                             true, value.temporaryBorrow, value.origin};
    if (value.temporaryBorrow || !hasStaticReadonlyView(descriptor))
      fail(span, "scoped view input cannot be saved for deferred calls", "E230");
  }

  const bool checkedCaptureEnvironment = closureEnvironment && value.type->kind == Kind::Closure &&
      value.origin.captures && !value.origin.captures->empty() && !value.origin.raw;
  // A tracked reference elsewhere in an aggregate does not prove that its
  // raw addresses, string views or slices will remain valid until cleanup.
  std::set<Type *> seen;
  auto untracked = [&](auto &&self, Type *type) -> bool {
    if (!seen.insert(type).second) return false;
    auto component = [&](Type *part) { return self(self, part); };
    switch (type->kind) {
    case Kind::Pointer:
    case Kind::View:
    case Kind::Slice:
      return true;
    case Kind::Optional:
    case Kind::Result:
    case Kind::Array:
    case Kind::Tuple:
    case Kind::Box:
      return std::ranges::any_of(type->parts, component);
    case Kind::Class:
      p.ensureSized(type, span);
      return std::ranges::any_of(type->fields, [&](const auto &field) { return component(field.type); });
    case Kind::Enum:
      p.ensureSized(type, span);
      return std::ranges::any_of(type->variants, [&](const auto &variant) {
        return std::ranges::any_of(variant.fields, component);
      });
    case Kind::Closure:
      return std::ranges::any_of(type->captures, [&](const auto &capture) {
        // Only the top-level environment being retained may use its actual
        // per-place loans. A closure elsewhere in an aggregate does not.
        return (capture.reference &&
                (!checkedCaptureEnvironment || type != value.type || !capture.scoped ||
                 (capture.writable &&
                  std::ranges::none_of(*value.origin.captures, &CapturedLoan::exclusive)))) ||
               component(capture.type);
      });
    default:
      return false;
    }
  };
  if (untracked(untracked, value.type))
    fail(span, "deferred calls cannot save pointers, views or other untracked borrows", "E230");
  if (!p.hasReference(value.type)) return;
  if (generatorItem && value.type->kind != Kind::Reference)
    fail(span, "a deferred aggregate borrow cannot be relocated in a generator", "E230");
  rejectTemporaryBorrow(value, span);
  if (!value.hasBorrowPayload()) return;
  // A direct package slot cannot leave scope. Do not generalize this to
  // projections or loaded addresses, whose owners may be replaced.
  if (value.type->kind == Kind::Reference && isa_and_nonnull<GlobalVariable>(value.value))
    return;
  auto expired = [&](int root) { return root < 0 || locals[root].scope > scope; };
  if (value.origin.raw || expired(value.origin.root) ||
      (value.origin.alternatives && std::ranges::any_of(*value.origin.alternatives, expired)))
    fail(span, "deferred borrow must have an owner that outlives the deferred call", "E230");
}

int Body::reserveDeferredArgument(ValueAt value, Span span, std::size_t scope) {
  if (value.type->kind != Kind::Pointer || generatorItem) {
    validateDeferredBorrow(value, span, scope);
    return -1;
  }
  // A Value argument snapshots the pointer, not the slot that held it.
  // Retain a known target for lifetime checks without granting exclusivity.
  rejectTemporaryBorrow(value, span);
  auto target = storedBorrow(value);
  if (target.root < 0 || !target.raw) return -1;
  requireSubposition(target, span);
  requireLiveRoot(target.root, false, span);
  if (locals[target.root].scope > scope)
    fail(span, "deferred pointer target would outlive its storage", "E230");
  auto id = borrowSlot(p.voidTy, scopes.size() - 1);
  locals[id].origin = std::move(target);
  locals[id].declaration = span;
  return id;
}

void Body::retainDeferredLocal(int i, std::size_t scope) {
  // A fully evaluated owning capture transfers cleanup responsibility to
  // the destination scope. Leave it in the old scope on registration failure.
  registerDrop(i, false);
  std::erase(scopes[locals[i].scope], i);
  locals[i].scope = scope;
  locals[i].relocatedDeferLoan = generatorItem != nullptr;
  locals[i].deferredLoan = true;
  scopes[scope].push_back(i);
  registerDrop(i, true);
}

void Body::clean(std::size_t depth) {
  for (std::size_t s = scopes.size(); s-- > depth;) {
    auto &scope = scopes[s];
    for (int id : scope) {
      const auto &loan = locals[id];
      if (!initialized[id] || !loan.deferredLoan || !loan.origin.raw || loan.origin.root < 0) continue;
      requireSubposition(loan.origin, loan.declaration);
      if (loan.origin.heapAllocation < 0 || !hasLiveAllocationOwner(loan.origin.heapAllocation))
        requireLiveRoot(loan.origin.root, false, loan.declaration);
    }
    std::vector<int> managed;
    for (int i : scope)
      if (locals[i].order) {
        endOwnedAllocations(i);
        managed.push_back(i);
      }
    if (managed.empty()) continue;
    if (managed.size() == 1) {
      dropLocal(managed.front());
      continue;
    }
    auto *choose = block("drop.scope"), *done = block("drop.scope.done");
    ir.CreateBr(choose);
    ir.SetInsertPoint(choose);
    Value *highest = ir.getInt32(0), *selected = ir.getInt32(0);
    for (unsigned i = 0; i < managed.size(); ++i) {
      auto *rank = ir.CreateLoad(ir.getInt32Ty(), locals[managed[i]].order);
      auto *newest = ir.CreateICmpUGT(rank, highest);
      highest = ir.CreateSelect(newest, rank, highest);
      selected = ir.CreateSelect(newest, ir.getInt32(i + 1), selected);
    }
    auto *dispatch = ir.CreateSwitch(selected, done, managed.size());
    for (unsigned i = 0; i < managed.size(); ++i) {
      auto *next = block("drop.newest");
      dispatch->addCase(ir.getInt32(i + 1), next);
      ir.SetInsertPoint(next);
      const auto &local = locals[managed[i]];
      ir.CreateStore(ir.getInt32(0), local.order);
      emitCleanup(managed[i]);
      ir.CreateBr(choose);
    }
    ir.SetInsertPoint(done);
  }
}

void Body::leave() {
  if (live()) clean(scopes.size() - 1);
  scopes.pop_back();
}

ValueAt Body::voidValue() {
  return {p.voidTy, Constant::getNullValue(p.storage(p.voidTy))};
}
ValueAt Body::neverValue() {
  return {p.neverTy};
}

void Body::emitCopy(Type *t, Value *source, Value *destination, Span span) {
  auto copy = [&](Type *field, Value *from, Value *to) {
    if (p.customCopy(field))
      ir.CreateCall(p.copyGlue(field, span), {from, to});
    else
      ir.CreateStore(ir.CreateLoad(p.storage(field), from), to);
  };
  auto component = [&](Type *field, unsigned i) {
    copy(field, ir.CreateStructGEP(t->ir, source, i), ir.CreateStructGEP(t->ir, destination, i));
  };
  auto copyTag = [&](unsigned index) {
    ir.CreateStore(Constant::getNullValue(t->ir), destination);
    auto *tag = ir.CreateLoad(cast<StructType>(t->ir)->getElementType(index),
                              ir.CreateStructGEP(t->ir, source, index));
    ir.CreateStore(tag, ir.CreateStructGEP(t->ir, destination, index));
    return tag;
  };
  if (t->kind == Kind::Text) {
    auto *value = ir.CreateLoad(t->ir, source);
    auto *owner = ir.CreateExtractValue(value, 2);
    auto *retain = block("text.retain"), *end = block("text.done");
    ir.CreateCondBr(ir.CreateIsNotNull(owner), retain, end);
    ir.SetInsertPoint(retain);
    ir.CreateAtomicRMW(AtomicRMWInst::Add, owner, ConstantInt::get(p.sizeTy->ir, 1),
                       p.module->getDataLayout().getABITypeAlign(p.sizeTy->ir), AtomicOrdering::Monotonic);
    ir.CreateBr(end);
    ir.SetInsertPoint(end);
    ir.CreateStore(value, destination);
  } else if (t->kind == Kind::Class) {
    if (p.attribute(*t->def.decl, "copy") == "enable") {
      auto methods = p.methods(t, "copy", false);
      if (!methods.empty()) {
        auto &f = p.function(methods.front(), p.classTypes(t), t);
        p.lower(f, evaluating);
        if (f.returnsInPlace)
          ir.CreateCall(f.ir, {source, destination});
        else
          ir.CreateStore(ir.CreateCall(f.ir, {source}), destination);
        return;
      }
    }
    for (const auto &f : t->fields) component(f.type, f.index);
  } else if (t->kind == Kind::Closure) {
    for (const auto &c : t->captures) {
      auto *field = c.reference ? p.pointer(c.type, !c.writable) : c.type;
      component(field, c.index);
      ir.CreateStore(ir.getTrue(), ir.CreateStructGEP(t->ir, destination, c.index + 1));
    }
  } else if (t->kind == Kind::Tuple) {
    for (unsigned i = 0; i < t->parts.size(); ++i) component(t->parts[i], i);
  } else if (t->kind == Kind::Array && t->count) {
    auto *start = ir.GetInsertBlock(), *loop = block("copy.array.loop"), *end = block("copy.array.end");
    ir.CreateBr(loop);
    ir.SetInsertPoint(loop);
    auto *i = ir.CreatePHI(p.sizeTy->ir, 2);
    i->addIncoming(ConstantInt::get(p.sizeTy->ir, 0), start);
    copy(t->parts[0], ir.CreateGEP(t->ir, source, {ir.getInt32(0), i}),
         ir.CreateGEP(t->ir, destination, {ir.getInt32(0), i}));
    auto *next = ir.CreateAdd(i, ConstantInt::get(p.sizeTy->ir, 1));
    i->addIncoming(next, ir.GetInsertBlock());
    ir.CreateCondBr(ir.CreateICmpULT(next, ConstantInt::get(p.sizeTy->ir, t->count)), loop, end);
    ir.SetInsertPoint(end);
  } else if (t->kind == Kind::Optional || t->kind == Kind::Result) {
    auto *tag = copyTag(0);
    auto *active = block("copy.present"), *end = block("copy.end");
    ir.CreateCondBr(t->kind == Kind::Optional ? tag : ir.CreateICmpEQ(tag, ir.getInt32(0)), active, end);
    ir.SetInsertPoint(active);
    component(t->parts[0], 1);
    ir.CreateBr(end);
    ir.SetInsertPoint(end);
  } else if (t->kind == Kind::Enum) {
    auto *tag = copyTag(0);
    auto *end = block("copy.enum.end");
    auto *dispatch = ir.CreateSwitch(tag, end, t->variants.size());
    for (const auto &v : t->variants) {
      if (v.fields.empty()) continue;
      auto *active = block("copy.variant");
      dispatch->addCase(ConstantInt::get(p.context, v.tag), active);
      ir.SetInsertPoint(active);
      for (unsigned i = 0; i < v.fields.size(); ++i) component(v.fields[i], v.offset + i);
      ir.CreateBr(end);
    }
    ir.SetInsertPoint(end);
  }
}

Value *Body::read(ValueAt v, Span span, bool take) {
  if (v.type->kind == Kind::Interface) fail(span, "an interface cannot be read by value");
  if (v.type == p.voidTy) return voidValue().value;
  if (v.value) {
    if (v.origin.checkedView) checkAccess(v, false, span);
    return v.value;
  }
  requireInit(v, span);
  checkAccess(v, false, span);
  noteReceiverPointerRead(v);
  if (v.local >= 0 && v.address == locals[v.local].slot && locals[v.local].constant)
    return locals[v.local].constant;
  if (!v.address) fail(span, "expression has no value");
  if (take && v.borrowed) {
    if (!p.copyable(v.type)) fail(span, "cannot copy value of type '" + v.type->name + "'", "E230");
    if (p.customCopy(v.type)) {
      if (!p.movable(v.type))
        fail(span, "copying this immovable value requires a final construction slot", "E290");
      auto *destination = slot(v.type, "copy.result");
      ir.CreateCall(p.copyGlue(v.type, span), {v.address, destination});
      return ir.CreateLoad(p.storage(v.type), destination);
    }
  }
  return ir.CreateLoad(p.storage(v.type), v.address);
}

ValueAt Body::wrap(Type *t, Value *v, bool present) {
  Value *out = Constant::getNullValue(t->ir);
  if (t->kind == Kind::Optional)
    out = ir.CreateInsertValue(out, ir.getInt1(present), 0);
  else if (!present)
    out = ir.CreateInsertValue(out, v, 0);
  if (present) out = ir.CreateInsertValue(out, v, 1);
  return {t, out, nullptr, false, -1, false, false, {}, !present};
}

ValueAt Body::coerce(ValueAt v, Type *t, Span span) {
  if (!t || v.type == t || v.type == p.neverTy) return v;
  if (canWidenFunctionSafety(v.type, t))
    return {t, read(v, span)};
  if (t->kind == Kind::Reference && v.type->kind == Kind::Reference && t->parts == v.type->parts &&
      (t->readOnly || !v.type->readOnly)) {
    return {t, read(v, span, false), nullptr, false, -1, false, v.temporaryBorrow, v.origin};
  }
  if (p.interfacePointerShape(v.type, t)) {
    auto *table = p.interfaceTable(v.type->parts[0], t->parts[0], span);
    const auto origin = storedBorrow(v);
    auto *view = ir.CreateInsertValue(PoisonValue::get(t->ir), read(v, span), 0);
    return {t, ir.CreateInsertValue(view, table, 1), nullptr, false, -1, false, v.temporaryBorrow, origin};
  }
  if (p.canNarrowAddressPermission(v.type, t))
    return {t, read(v, span), nullptr, false, -1, false, v.temporaryBorrow,
            t->kind == Kind::Pointer ? storedBorrow(v) : v.origin};
  if (t == p.viewTy && v.type == p.textTy)
    return trackView({t, textView(v, span), nullptr, false, -1, false, v.temporaryBorrow, textViewOrigin(v)}, span);
  if (t->kind == Kind::Result && v.type == p.errorTy) return wrap(t, read(v, span), false);
  if (t->kind == Kind::Result || t->kind == Kind::Optional) {
    auto inner = coerce(v, t->parts[0], span);
    if (!p.wrappedReadonlyView(t)) rejectViewEscape(inner, span);
    auto wrapped = wrap(t, read(inner, span), true);
    wrapped.temporaryBorrow = inner.temporaryBorrow;
    wrapped.origin = inner.origin;
    wrapped.noPayload = inner.noPayload;
    return wrapped;
  }
  if (t->kind == Kind::Generator && v.type->kind == Kind::Generator)
    fail(span, "different generator factories have different concrete types; use separate bindings", "E201");
  fail(span, "expected '" + t->name + "', found '" + v.type->name + "'", "E201");
}

Borrow Body::textViewOrigin(ValueAt source) {
  if (source.type == p.viewTy) return source.origin.raw || source.origin.checkedView ? source.origin : Borrow{};
  auto checked = viewOrigin(source, true);
  if (checked.checkedView) return checked;
  if (source.type != p.textTy || !source.address) return {};
  auto origin = source.origin;
  // An alias without a tracked origin is not the owner of the bytes.
  if (origin.root < 0 && !origin.raw && origin.addressValueParameter < 0 &&
      source.local >= 0 && !locals[source.local].fixedAlias && !locals[source.local].reference)
    origin.root = source.local;
  if ((origin.root < 0 && origin.addressValueParameter < 0) ||
      !origin.canProjectFields || origin.alternatives || origin.captures) return {};
  if (origin.root >= 0 && locals[origin.root].refCapture &&
      !locals[origin.root].reference && locals[origin.root].name != "self") return {};
  // The view denotes the string's bytes, not the descriptor slot. Replacing
  // the descriptor invalidates this projection even when the slot survives.
  origin.fields.push_back(std::numeric_limits<unsigned>::max());
  trackSubposition(origin);
  origin.raw = true;
  origin.canProjectFields = false;
  return origin;
}

Borrow Body::viewOrigin(ValueAt source, bool ownsStorage, bool force) const {
  if (source.origin.checkedView) return source.origin;
  if ((!checkedViewReturn && !force) || !ownsStorage || !source.address || source.origin.raw) return {};
  auto origin = source.origin;
  if (origin.root < 0) origin.root = source.local;
  if (origin.root < 0 || (locals[origin.root].refCapture && !locals[origin.root].reference &&
                          locals[origin.root].name != "self"))
    return {};
  origin.checkedView = true;
  return origin;
}

ValueAt Body::trackView(ValueAt value, Span span) {
  if (!value.origin.checkedView) return value;
  if (value.origin.root < 0 || value.origin.raw)
    fail(span, "cannot prove the owner of a checked readonly view", "E230");
  // A temporary-backed value may be used within this expression but
  // recordBorrow will still reject storing it in a user binding.
  auto loan = value;
  loan.temporaryBorrow = false;
  pinBorrow(loan, span, scopes.size() - 1);
  return value;
}

void Body::rejectViewEscape(ValueAt value, Span span) {
  if (value.origin.checkedView)
    fail(span, "checked readonly view cannot cross an untracked storage or call boundary", "E230");
}

Value *Body::textView(ValueAt value, Span span) {
  auto *raw = read(value, span, false);
  if (value.type == p.viewTy) {
    if (value.origin.raw && value.origin.subposition >= 0) requireSubposition(value.origin, span);
    return raw;
  }
  if (!value.borrowed && p.heapAvailable()) {
    auto *constant = dyn_cast<Constant>(raw);
    auto *storage = constant ? constant->getAggregateElement(2u) : nullptr;
    if (!storage || !storage->isNullValue())
      fail(span, "bind the owning string before borrowing a text view", "E230");
  }
  auto *view = ir.CreateInsertValue(Constant::getNullValue(p.viewTy->ir), ir.CreateExtractValue(raw, 0), 0);
  return ir.CreateInsertValue(view, ir.CreateExtractValue(raw, 1), 1);
}

void Body::disposeTemporary(ValueAt value, Span span) {
  if (!value.borrowed && p.drops(value.type)) drop(value.type, asPointer(value, span).value);
}

ValueAt Body::payload(ValueAt source, unsigned i, Type *t) {
  if (source.address) {
    Value *address;
    if (source.type->kind == Kind::Array)
      address = ir.CreateInBoundsGEP(source.type->ir, source.address, {ir.getInt32(0), ir.getInt32(i)});
    else
      address = ir.CreateStructGEP(source.type->ir, source.address, i);
    auto origin = source.origin;
    const bool trackedClassSlot = source.type->kind == Kind::Class && source.local >= 0 &&
                                  source.address == locals[source.local].slot &&
                                  !locals[source.local].reference && locals[source.local].origin.elements;
    if ((((source.type->kind == Kind::Tuple || source.type->kind == Kind::Enum) && source.local >= 0 &&
          source.address == locals[source.local].slot && !locals[source.local].reference) ||
         trackedClassSlot) && !p.hasReference(source.type))
      origin = {source.local};
    const bool scalar = t->kind == Kind::Int || t->kind == Kind::Float ||
                        t->kind == Kind::Bool || t->kind == Kind::Char;
    if (source.type->kind == Kind::Tuple && p.hasReference(source.type) && scalar &&
        source.local >= 0 && !locals[source.local].refCapture &&
        source.address == locals[source.local].slot) {
      origin = {source.local, -1, false, {}, {i}};
    } else if (source.type->kind == Kind::Class && t->kind == Kind::Pointer &&
               !trackedClassSlot && !storedBorrow(source).elements &&
               !(source.type == owner && origin.root >= 0 && origin.fields.empty() &&
                 locals[origin.root].name == "self" && locals[origin.root].borrowedParameter)) {
      origin = {};
    } else if (source.type->kind == Kind::Array) {
      origin.canProjectFields = false;
    } else if ((source.type->kind == Kind::Class || source.type->kind == Kind::Tuple ||
                source.type->kind == Kind::Enum) &&
               !p.hasReference(source.type) && !origin.alternatives &&
               origin.canProjectFields) {
      origin.fields.push_back(i);
    }
    ValueAt projected{t, nullptr, address, source.writable, source.local, source.borrowed,
                      source.temporaryBorrow, origin};
    projected.receiverPointerField = source.receiverPointerField;
    projected.indirectPlace = source.indirectPlace;
    return projected;
  }
  auto origin = source.origin;
  if (origin.elements) {
    auto item = origin.elements->find(i);
    origin = item == origin.elements->end() ? Borrow{} : item->second;
  } else if (source.type->kind == Kind::Tuple || source.type->kind == Kind::Array ||
             (source.type->kind == Kind::Class && !p.hasReference(source.type))) {
    origin = {};
  }
  return {t,
          ir.CreateExtractValue(source.value, i),
          nullptr,
          false,
          -1,
          false,
          source.temporaryBorrow,
          origin};
}

ValueAt Body::asPointer(ValueAt v, Span span) {
  rejectViewEscape(v, span);
  if (p.hasReference(v.type)) fail(span, "a raw address cannot expose reference storage", "E230");
  requireInit(v, span);
  if (v.address) {
    checkAccess(v, false, span);
    if (v.local >= 0 && !locals[v.local].reference && v.origin.raw && v.address == locals[v.local].slot) {
      v.origin = {v.local, -1};
    }
    // A local alias supplies an address, but it does not own the target.
    // For a place reached through an untracked pointer, keep the origin
    // unknown instead of tying the address to the alias's lexical lifetime.
    if (v.origin.root < 0 && !v.origin.untrackedSliceElement &&
        v.local >= 0 && !locals[v.local].reference && !locals[v.local].refCapture)
      v.origin.root = v.local;
    v.origin.raw = true;
    v.origin.elements.reset();
    return {
        p.pointer(v.type, !v.writable), v.address, nullptr, false, -1, false, v.temporaryBorrow, v.origin};
  }
  auto *t = slot(v.type, "temporary");
  ir.CreateStore(read(v, span), t);
  return {p.pointer(v.type, true), t};
}

ValueAt Body::returnExpression(const Ast &n) {
  if (!returnDestination) return expression(n, result);
  if (constructingReturn)
    fail(n->span, "cannot return another immovable aggregate during return-slot construction", "E290");
  llvm::SaveAndRestore constructingResult(constructingReturn, true);
  const bool fallible = result->kind == Kind::Result;
  auto *object = fallible ? result->parts[0] : result;
  LocalConstruction placement{n.get(), object, nullptr, returnDestination};
  llvm::SaveAndRestore target(localConstruction, &placement);
  if (fallible && n->kind == NodeKind::Fields && n->children.size() == n->names.size())
    fail(n->span, "aggregate literal needs an explicit class type for a wrapped return", "E201");
  return expression(n, fallible ? nullptr : result);
}

void Body::emitReturn(ValueAt value, Span span) {
  if (generatorItem) {
    if (value.type != p.voidTy)
      fail(span, "a generator ends with 'return;'; use yield to produce an item", "E231");
    finishGenerator();
    return;
  }
  if (value.type == p.neverTy) return;
  if (result == p.neverTy) fail(span, "never function cannot return normally");
  const bool fallibleInPlace = returnDestination && result->kind == Kind::Result;
  if (fallibleInPlace && value.type == p.errorTy) {
    auto *error = read(value, span);
    llvm::SaveAndRestore restore(initialized);
    clean(0);
    ir.CreateRet(error);
    return;
  }
  // Validate the successful object with the same ownership and escape checks
  // as a plain in-place return. The status is the only value returned in SSA.
  llvm::SaveAndRestore successType(result, fallibleInPlace ? result->parts[0] : result);
  value = coerce(value, result, span);
  rejectTemporaryBorrow(value, span);
  std::optional<CaptureAddress> captureAddress;
  if (closure && carriesBorrow(result)) {
    const auto &origin = value.origin;
    if (origin.raw && origin.root >= 0 && !origin.alternatives && !origin.captures &&
        origin.canProjectFields && !origin.independentHeap && locals[origin.root].lambdaCapture >= 0)
      captureAddress = CaptureAddress{static_cast<unsigned>(locals[origin.root].lambdaCapture), origin.fields};
    if (!sawCaptureReturn) closure->captureAddressResult = captureAddress;
    else if (closure->captureAddressResult != captureAddress) closure->captureAddressResult.reset();
    sawCaptureReturn = true;
  }
  if (consumedSelf >= 0 && carriesBorrow(result) &&
      (value.origin.protects(consumedSelf) ||
       std::ranges::any_of(consumedFields, [&](const auto &field) { return value.origin.protects(field.local); })))
    fail(span, "cannot return the address of a consumed receiver or its fields", "E230");
  const auto returnedOrigin = result->kind == Kind::Pointer || result->kind == Kind::Tuple ||
                              result->kind == Kind::Array || result->kind == Kind::Class ||
                              result->kind == Kind::Enum
                                  ? storedBorrow(value) : value.origin;
  if (carriesBorrow(result) || returnedOrigin.elements) {
    auto localStorage = [&](int root) {
      return root >= 0 && !locals[root].borrowedParameter && !locals[root].refCapture &&
             !(captureAddress && root == value.origin.root);
    };
    auto escapes = [&](auto &&self, const Borrow &origin) -> bool {
      if (origin.heapAllocation >= 0) {
        requireSubposition(origin, span);
        // The first Box slot is not proof of a local escape once ownership
        // has left that slot (for example, passed to another function).
        if (!stillOwnsAllocation(origin.root, origin.heapAllocation)) return false;
      }
      if (origin.raw && (origin.allRawOriginsLocal || localStorage(origin.root) ||
          (origin.alternatives && std::ranges::any_of(*origin.alternatives, localStorage))))
        return true;
      return origin.elements && std::ranges::any_of(*origin.elements, [&](const auto &element) {
        return self(self, element.second);
      });
    };
    const auto &returned = returnedOrigin;
    if (escapes(escapes, returned))
      fail(span, "the address of local storage cannot escape through a return", "E230");
    if (result->kind == Kind::Pointer || isStorageView(result) ||
        (addressWrapperPayload(result) && value.hasViewPayload())) {
      // An absent Optional or failed Result contains no address and cannot
      // invalidate proof of the source for the present branch.
      // Summarize identities already proven by source analysis, rather than
      // guessing from a signature or looking for a specific return spelling.
      // An opaque element projection is still tied to a known enclosing
      // storage generation. Do not treat general imprecise joins this way.
      const bool trackedElements = returned.subposition >= 0 && !returned.fields.empty() &&
                                   returned.fields.back() == std::numeric_limits<unsigned>::max();
      const int source = returned.raw && !returned.alternatives && !returned.captures &&
                         !returned.independentHeap &&
                         (isStorageView(result) || addressWrapperPayload(result) || returned.canProjectFields || trackedElements)
                             ? (returned.root >= 0 ? locals[returned.root].addressParameter
                                                   : returned.addressValueParameter)
                             : -1;
      // A storage view is not a projectable place, but its proven backing storage
      // may itself be a projection (for example, a container field).
      const bool trackedView = isDirectOrWrappedStorageView(result) &&
                               (returned.subposition >= 0 || returned.addressValueParameter >= 0);
      auto fields = source >= 0 && (trackedView || trackedElements || returned.canProjectFields)
                        ? returned.fields : std::vector<unsigned>{};
      if (!sawPointerReturn) {
        returnedAddressParameter = source;
        returnedAddressFields = std::move(fields);
      } else if (returnedAddressParameter != source || returnedAddressFields != fields) {
        returnedAddressParameter = -1;
        returnedAddressFields.clear();
      }
      sawPointerReturn = true;
    }
  }
  if (result->kind == Kind::Class && !p.hasReference(result)) {
    ReturnedFieldAddresses fields;
    if (returnedOrigin.elements) {
      for (const auto &[field, source] : *returnedOrigin.elements) {
        if (!source.raw || !source.canProjectFields || source.alternatives ||
            source.captures || source.independentHeap || source.elements) continue;
        const int parameter = source.root >= 0 ? locals[source.root].addressParameter
                                               : source.addressValueParameter;
        if (parameter >= 0) fields.emplace(field, ReturnedFieldAddress{parameter, source.fields});
      }
    }
    // Preserve only the same proof on every normal return. An unknown or
    // different source is not interchangeable with a known caller slot.
    if (!sawClassReturn) returnedFieldAddresses = std::move(fields);
    else std::erase_if(returnedFieldAddresses, [&](const auto &item) {
      auto next = fields.find(item.first);
      return next == fields.end() || next->second != item.second;
    });
    sawClassReturn = true;
  }
  if (checkedViewReturn) {
    const bool absent = p.wrappedReadonlyView(result) && !value.origin.checkedView && !value.hasViewPayload();
    if (!absent && (!value.origin.checkedView || value.origin.root != returnRoot || value.origin.alternatives))
      fail(span, "returned view must borrow from its declared source", "E230");
  } else {
    rejectViewEscape(value, span);
  }
  if (p.hasReference(result) && value.hasBorrowPayload() &&
      (returnRoot < 0 || value.origin.root != returnRoot || value.origin.alternatives))
    fail(span, "returned reference must borrow from its declared source", "E230");
  if (returnDestination && (!value.constructedInPlace || value.address != returnDestination))
    fail(span, "immovable returns require aggregate construction in the final return slot", "E290");
  auto *returned = returnDestination ? nullptr : read(value, span);
  {
    // Return has no successor in this path. In particular, cleanup emitted
    // for postfix propagation must not invalidate the success edge's state.
    llvm::SaveAndRestore restore(initialized);
    clean(0);
  }
  if (constructing && result->kind == Kind::Result) {
    auto *rollback = block("init.rollback"), *done = block("init.done");
    ir.CreateCondBr(ir.CreateICmpNE(ir.CreateExtractValue(returned, 0), ir.getInt32(0)), rollback, done);
    ir.SetInsertPoint(rollback);
    for (auto f = owner->fields.rbegin(); f != owner->fields.rend(); ++f)
      if (constructed.contains(f->index) && p.drops(f->type))
        drop(f->type, ir.CreateStructGEP(owner->ir, fn->getArg(0), f->index));
    ir.CreateBr(done);
    ir.SetInsertPoint(done);
  }
  if (fallibleInPlace)
    ir.CreateRet(ir.getInt32(0));
  else if (result == p.voidTy || returnDestination)
    ir.CreateRetVoid();
  else
    ir.CreateRet(returned);
}

void Body::checkUnwrap(Value *present, Span span, Value *error, Value *message) {
  if (p.options.profile != "hosted" || evaluating) {
    guard(ir, present);
    return;
  }
  guard(ir, present, [&] {
    auto *ptr = PointerType::getUnqual(p.context);
    auto print =
        p.module->getOrInsertFunction("fprintf", FunctionType::get(ir.getInt32Ty(), {ptr, ptr}, true));
    auto flush = p.module->getOrInsertFunction("fflush", FunctionType::get(ir.getInt32Ty(), {ptr}, false));
    auto *stream = p.standardStream(ir, true);
    ir.CreateCall(print, {stream, p.bytes("%s\n"), p.bytes("VAQRIN_TRAP:InvalidUnwrap")});
    if (error)
      ir.CreateCall(print, {stream, p.bytes("ErrorId: %u\n"), error});
    if (message) {
      auto write = p.module->getOrInsertFunction(
          "fwrite", FunctionType::get(p.sizeTy->ir, {ptr, p.sizeTy->ir, p.sizeTy->ir, ptr}, false));
      ir.CreateCall(print, {stream, p.bytes("%s"), p.bytes("expect: ")});
      ir.CreateCall(write, {ir.CreateExtractValue(message, 0), ConstantInt::get(p.sizeTy->ir, 1),
                            ir.CreateExtractValue(message, 1), stream});
      ir.CreateCall(print, {stream, p.bytes("%s"), p.bytes("\n")});
    }
    if (p.options.debug && span.source) {
      auto line = sourcePosition(span).line;
      auto detail = span.source->path + ":" + std::to_string(line) + ": " +
                    (message ? "expect()" : "unwrap()") + (error ? " called on error" : " called on null");
      if (!functionName.empty()) detail += " in " + functionName;
      ir.CreateCall(print, {stream, p.bytes("%s\n"), p.bytes(detail)});
    }
    ir.CreateCall(flush, {stream});
  });
}

ValueAt Body::sourceLocation(Type *type, Span span) {
  p.ensureSized(type, span);
  auto size = [&](std::size_t value) { return ConstantInt::get(p.sizeTy->ir, value); };
  auto text = [&](std::string_view value) {
    return ConstantStruct::get(cast<StructType>(p.viewTy->ir), {p.bytes(std::string(value)), size(value.size())});
  };
  const auto position = sourcePosition(span);
  return {type, ConstantStruct::get(cast<StructType>(type->ir), {
      text(span.source ? std::string_view(span.source->path) : std::string_view{}),
      size(position.line), size(position.column), text(functionName)})};
}

void Body::setDebug(Span span) {
  if (!debug || !span.source) return;
  const auto position = sourcePosition(span);
  ir.SetCurrentDebugLocation(DILocation::get(p.context, position.line, position.column, debug));
}

DIType *Program::debugType(Type *t) {
  if (auto known = debugTypes.find(t); known != debugTypes.end()) return known->second;
  DIType *out = nullptr;
  switch (t->kind) {
  case Kind::Void:
  case Kind::Never:
    break;
  case Kind::Bool:
    out = debug->createBasicType(t->name, 1, dwarf::DW_ATE_boolean);
    break;
  case Kind::Char:
    out = debug->createBasicType(t->name, 32, dwarf::DW_ATE_UTF);
    break;
  case Kind::Int:
    out = debug->createBasicType(t->name, t->bits, t->sign ? dwarf::DW_ATE_signed : dwarf::DW_ATE_unsigned);
    break;
  case Kind::Float:
    out = debug->createBasicType(t->name, t->bits, dwarf::DW_ATE_float);
    break;
  case Kind::Error:
    out = debug->createBasicType(t->name, 32, dwarf::DW_ATE_unsigned);
    break;
  case Kind::Array: {
    const auto &layout = module->getDataLayout();
    auto *range = debug->getOrCreateSubrange(0, t->count);
    out = debug->createArrayType(layout.getTypeSizeInBits(t->ir).getFixedValue(),
                                 layout.getABITypeAlign(t->ir).value() * 8, debugType(t->parts[0]),
                                 debug->getOrCreateArray({range}));
    break;
  }
  case Kind::Class:
  case Kind::Box:
  case Kind::Tuple:
  case Kind::Optional:
  case Kind::Result: {
    ensureSized(t, t->def.decl ? t->def.decl->span : Span{});
    auto *file = unit->getFile();
    unsigned line = 0;
    if (t->def.decl) {
      const auto span = t->def.decl->span;
      const std::filesystem::path path(span.source->path);
      file = debug->createFile(path.filename().string(), path.parent_path().string());
      line = sourcePosition(span).line;
    }
    const auto &layout = module->getDataLayout();
    auto *structure = cast<StructType>(t->ir);
    auto *offsets = layout.getStructLayout(structure);
    const auto size = layout.getTypeAllocSizeInBits(structure).getFixedValue();
    const auto alignment = layout.getABITypeAlign(structure).value() * 8;
    const auto name = bindingType(t, t->def.decl ? t->def.decl->span.source : nullptr);
    auto *forward = debug->createReplaceableCompositeType(dwarf::DW_TAG_structure_type, name, file, file,
                                                          line, 0, size, alignment);
    debugTypes.emplace(t, forward);
    SmallVector<Metadata *> members;
    auto field = [&](unsigned index, StringRef name, DIType *type) {
      auto *storage = structure->getElementType(index);
      members.push_back(debug->createMemberType(
          forward, name, file, line, layout.getTypeSizeInBits(storage).getFixedValue(),
          layout.getABITypeAlign(storage).value() * 8, offsets->getElementOffsetInBits(index),
          DINode::FlagZero, type));
    };
    if (t->kind == Kind::Class) {
      for (const auto &member : t->fields)
        field(member.index, member.decl->name, debugType(member.type));
    } else if (t->kind == Kind::Box) {
      field(0, "pointee", debug->createPointerType(debugType(t->parts[0]), pointerBits()));
    } else if (t->kind == Kind::Tuple) {
      for (unsigned i = 0; i < t->parts.size(); ++i)
        field(i, "item" + std::to_string(i), debugType(t->parts[i]));
    } else {
      const bool optional = t->kind == Kind::Optional;
      field(0, optional ? "present" : "error", debugType(optional ? boolTy : errorTy));
      if (t->parts[0] != voidTy && t->parts[0] != neverTy) field(1, "value", debugType(t->parts[0]));
    }
    out = debug->createStructType(file, name, file, line, size, alignment, DINode::FlagZero, nullptr,
                                  debug->getOrCreateArray(members));
    out = debug->replaceTemporary(TempDICompositeType(forward), cast<DICompositeType>(out));
    debugTypes[t] = out;
    break;
  }
  case Kind::Pointer:
  case Kind::Reference: {
    if (!t->ir->isPointerTy()) {
      out = debug->createUnspecifiedType(t->name);
      break;
    }
    auto *pointee = t->parts[0];
    auto *description =
        pointee->kind == Kind::Pointer ? debug->createUnspecifiedType(pointee->name) : debugType(pointee);
    if (t->readOnly) description = debug->createQualifiedType(dwarf::DW_TAG_const_type, description);
    out = t->kind == Kind::Reference
              ? debug->createReferenceType(dwarf::DW_TAG_reference_type, description, pointerBits())
              : debug->createPointerType(description, pointerBits());
    break;
  }
  default:
    out = debug->createUnspecifiedType(t->name);
    break;
  }
  debugTypes.emplace(t, out);
  return out;
}

void Body::debugValue(int id, bool alive) {
  auto &l = locals[id];
  if (!l.debug || !ir.getCurrentDebugLocation()) return;
  auto *location = ir.getCurrentDebugLocation().get();
  if (alive && l.reference)
    p.debug->insertDbgValueIntrinsic(l.slot, l.debug, p.debug->createExpression(), location,
                                     ir.GetInsertBlock());
  else if (alive && l.debugParameter)
    p.debug->insertDbgValueIntrinsic(l.slot, l.debug, p.debug->createExpression({dwarf::DW_OP_deref}),
                                     location, ir.GetInsertBlock());
  else if (alive)
    p.debug->insertDeclare(l.slot, l.debug, p.debug->createExpression(), location, ir.GetInsertBlock());
  else
    p.debug->insertDbgValueIntrinsic(PoisonValue::get(p.storage(l.type)), l.debug,
                                     p.debug->createExpression(), location, ir.GetInsertBlock());
}

void Body::debugLocal(int id, Span span, unsigned argument) {
  if (!debug || locals[id].type->kind == Kind::Interface) return;
  auto previous = ir.getCurrentDebugLocation();
  setDebug(span);
  auto &local = locals[id];
  auto line = ir.getCurrentDebugLocation().getLine();
  auto *type = p.debugType(local.reference ? local.reference : local.type);
  if (argument) {
    local.debug = p.debug->createParameterVariable(debug, local.name, argument, debug->getFile(), line, type);
    local.debugParameter = true;
    auto before = fn->getEntryBlock().getFirstInsertionPt();
    if (!local.refCapture)
      p.debug->insertDbgValueIntrinsic(fn->getArg(argument - 1), local.debug, p.debug->createExpression(),
                                       ir.getCurrentDebugLocation().get(), before);
  } else
    local.debug = p.debug->createAutoVariable(debug, local.name, debug->getFile(), line, type);
  if (initialized[id]) debugValue(id, true);
  ir.SetCurrentDebugLocation(previous);
}

void Body::build(FunctionEntry &entry) {
  const auto &d = *entry.def.decl;
  if (!d.expandedPackName.empty()) activePack = &d;
  if (entry.returnsInPlace) {
    returnDestination = fn->getArg(fn->arg_size() - 1);
    returnDestination->setName("result.destination");
  }
  unsafeDepth = d.unsafe;
  functionName = owner ? owner->name + "." + d.name : d.name;
  if (p.debug) {
    std::filesystem::path path(d.span.source->path);
    auto *src = p.debug->createFile(path.filename().string(), path.parent_path().string());
    unsigned line =
        std::count(d.span.source->bytes.begin(),
                   d.span.source->bytes.begin() + static_cast<std::ptrdiff_t>(d.span.begin), '\n') +
        1;
    SmallVector<Metadata *> types{p.debugType(result)};
    for (auto *param : entry.parameters)
      types.push_back(p.debugType(param));
    debug = p.debug->createFunction(src, d.name, fn->getName(), src, line,
                                    p.debug->createSubroutineType(p.debug->getOrCreateTypeArray(types)), line,
                                    DINode::FlagZero, DISubprogram::SPFlagDefinition);
    fn->setSubprogram(debug);
  }
  if (owner)
    for (const auto &[name, value] : owner->comptimeArguments)
      bindConstant(name, value.first, value.second, d.span);
  unsigned index = 0, runtime = 0;
  auto borrowArgument = p.borrowParameter(entry.def, entry.parameters, entry.result, owner && !d.associated);
  checkedViewReturn = borrowArgument >= 0 && p.checkedViewResult(result);
  if (owner && !d.associated) {
    auto *arg = fn->getArg(runtime++);
    ++index;
    arg->setName("self");
    auto id = d.consumingReceiver
                  ? bind("self", owner, true, ir.CreateLoad(owner->ir, arg), d.span)
                  : bind("self", entry.parameters[0], false, arg, d.span);
    if (d.consumingReceiver) {
      consumedSelf = id;
      if (p.methods(owner, "deinit", false).empty()) {
        auto *address = locals[id].slot;
        auto scope = locals[id].scope;
        for (const auto &field : owner->fields) {
          const auto local = static_cast<int>(locals.size());
          auto *slot = ir.CreateStructGEP(owner->ir, address, field.index);
          auto *alive = p.drops(field.type) ? rawSlot(ir.getInt1Ty(), "receiver.field.alive") : nullptr;
          if (alive) ir.CreateStore(ir.getTrue(), alive);
          locals.push_back({" <receiver field " + field.decl->name + ">", field.type, slot, nullptr, nullptr,
                            false, scope, !field.decl->readOnly});
          scopes[scope].push_back(local);
          initialized.push_back(true);
          consumedFields.push_back({local, alive});
        }
      }
    } else {
      setBindingOrigin(id, {id, -1, true});
      locals[id].borrowedParameter = true;
      if (result->kind == Kind::Pointer || isStorageView(result) || addressWrapperPayload(result) || result->kind == Kind::Class)
        locals[id].addressParameter = 0;
    }
    if (borrowArgument == 0) returnRoot = id;
    debugLocal(id, d.span, runtime);
  }
  for (const auto &param : d.params) {
    auto *t = entry.parameters[index++];
    if (param.comptime) {
      bindConstant(param.name, t, entry.constants.at(param.name).second, param.span);
    } else {
      auto *arg = fn->getArg(runtime++);
      arg->setName(param.name);
      const bool placed = entry.valueParametersInPlace && p.inPlaceValueParameter(t);
      auto id = bind(param.name, t, true, placed ? nullptr : arg, param.span, {}, placed ? arg : nullptr);
      indexLocal(id, param.span);
      if (auto contract = callableContractSyntax(d, param.type)) {
        locals[id].callableContract = contract->callableReceiver;
        locals[id].callableContractUnsafe = contract->text.starts_with("unsafe");
      }
      // A moved closure owns its environment. Its captured referents live
      // outside this parameter slot, even after moving the environment again.
      if (p.hasReference(t) && !(t->kind == Kind::Closure && owningParameterMode(parameterMode(param.type))))
        locals[id].origin.root = id;
      locals[id].borrowedParameter = t->kind == Kind::Reference;
      // A view may come from borrowed owning storage.
      // emitReturn summarizes the parameter only when the returned origin proves it.
      if (locals[id].borrowedParameter &&
          (t->parameterMode == ParameterMode::In || t->parameterMode == ParameterMode::Mut) &&
          ((result->kind == Kind::Pointer &&
            (t->parts[0] == result->parts[0] || t->parts[0]->kind == Kind::Array ||
             t->parts[0]->kind == Kind::Tuple || t->parts[0]->kind == Kind::Class ||
             ((t->parts[0]->kind == Kind::Optional || t->parts[0]->kind == Kind::Result) &&
              t->parts[0]->parts[0] == result->parts[0]))) ||
           isStorageView(result) || addressWrapperPayload(result) || result->kind == Kind::Class))
        locals[id].addressParameter = static_cast<int>(index) - 1;
      // Address provenance for a value parameter describes its payload,
      // not the local copy of the pointer or slice descriptor.
      if ((t->kind == Kind::Pointer || t->kind == Kind::Slice) &&
          (result->kind == Kind::Pointer || isStorageView(result) || addressWrapperPayload(result) ||
           result->kind == Kind::Class)) {
        Borrow origin;
        origin.raw = true;
        origin.addressValueParameter = static_cast<int>(index) - 1;
        setBindingOrigin(id, origin);
      }
      locals[id].origin.checkedView = p.scopedViewInput(t);
      if (borrowArgument == static_cast<int>(index) - 1) returnRoot = id;
      debugLocal(id, param.span, runtime);
    }
  }
  for (const auto &g : d.generics)
    if (g.comptime) {
      auto [type, value] = entry.constants.at(g.name);
      bindConstant(g.name, type, value, g.span);
    }
  if (owner && !d.associated && d.name == "init") {
    constructing = true;
    std::map<std::string, Ast> values;
    for (const auto &[key, n] : d.initializers)
      if (!values.emplace(key, n).second) fail(n->span, "duplicate field initializer");
    if (auto delegate = values.find("self"); delegate != values.end()) {
      if (values.size() != 1) fail(d.span, "constructor delegation cannot be mixed with field initializers");
      auto call = std::make_shared<Node>(*delegate->second);
      call->kind = NodeKind::Call;
      call->children.insert(call->children.begin(), nullptr);
      auto completed = invoke(call, p.methods(owner, "init", false), {},
                              ValueAt{owner, nullptr, fn->getArg(0), true}, owner, true);
      if (live() && completed.type->kind == Kind::Result) {
        if (result->kind != Kind::Result) fail(d.span, "delegation to a fallible constructor requires !void");
        auto *status = ir.CreateExtractValue(completed.value, 0);
        auto *ok = block("delegate.ok"), *bad = block("delegate.error");
        ir.CreateCondBr(ir.CreateICmpEQ(status, ir.getInt32(0)), ok, bad);
        ir.SetInsertPoint(bad);
        emitReturn({p.errorTy, status}, d.span);
        ir.SetInsertPoint(ok);
      }
      if (live())
        for (const auto &field : owner->fields)
          constructed.insert(field.index);
      values.erase(delegate);
    }
    for (const auto &field : owner->fields) {
      if (!live() || constructed.contains(field.index)) continue;
      Ast initializer = field.decl->body;
      if (auto i = values.find(field.decl->name); i != values.end()) {
        if (i->second->children.size() != 1) fail(i->second->span, "field initializer expects one value");
        indexField(i->second->span, owner, *field.decl);
        initializer = i->second->children[0];
        values.erase(i);
      }
      if (!initializer) fail(d.span, "missing initializer for field '" + field.decl->name + "'");
      auto *address = ir.CreateStructGEP(owner->ir, fn->getArg(0), field.index);
      LocalConstruction placement{initializer.get(), field.type, nullptr, address};
      llvm::SaveAndRestore destination(localConstruction, &placement);
      auto val = expression(initializer, field.type);
      if (val.type == p.neverTy) break;
      rejectViewEscape(val, initializer->span);
      if (!placement.address) ir.CreateStore(read(val, initializer->span), address);
      constructed.insert(field.index);
    }
    if (!values.empty()) fail(d.span, "unknown constructor field '" + values.begin()->first + "'");
  }
  if (live()) {
    auto v = sequence(d.body, result, false, true);
    if (live()) emitReturn(v, d.body->tail ? d.body->tail->span : d.body->span);
  }
  entry.returnedAddressParameter = returnedAddressParameter;
  entry.returnedAddressFields = std::move(returnedAddressFields);
  entry.returnedFieldAddresses = std::move(returnedFieldAddresses);
  if (d.readOnly) entry.entryReceiverPointerReads = std::move(entryReceiverPointerReads);
}

void Body::bindConstant(const std::string &name, Type *type, Constant *constant, Span span) {
  auto id = bind(name, type, false, constant, span);
  locals[id].constant = constant;
}

Constants Body::visibleConstants() const {
  Constants constants;
  std::set<std::string> seen;
  for (auto s = scopes.rbegin(), end = scopes.rend() - firstVisibleScope; s != end; ++s)
    for (int i : llvm::reverse(*s)) {
      const auto &local = locals[i];
      if (seen.insert(local.name).second && local.constant)
        constants.emplace(local.name, std::pair{local.type, local.constant});
    }
  if (defaultInitializerConstants)
    for (const auto &[name, value] : *defaultInitializerConstants)
      if (!seen.contains(name)) constants.try_emplace(name, value);
  return constants;
}

void Body::importRuntimeNames(const Body &context) {
  std::set<std::string> seen;
  for (const auto &scope : llvm::reverse(ArrayRef(context.scopes).drop_front(context.firstVisibleScope)))
    for (int id : llvm::reverse(scope)) {
      const auto &local = context.locals[id];
      if (local.name.empty() || local.name.front() == ' ' || !seen.insert(local.name).second || local.constant)
        continue;
      int runtime = borrowSlot(local.type, 0);
      locals[runtime].name = local.name;
      locals[runtime].runtimeOnly = true;
    }
}

Type *Body::parseType(const Ast &n) {
  return p.type(n, lexicalFile(), generics, visibleConstants());
}

Value *Body::branchDestination(const Ast &n, Type *type) {
  if (!type || !localConstruction ||
      localConstruction->initializer != n.get() ||
      (localConstruction->expected && localConstruction->expected != type))
    return nullptr;
  p.ensureSized(type, n->span);
  if (p.inPlaceReturnObject(type) != type) return nullptr;
  return localConstruction->destination ? localConstruction->destination : slot(type, "branch.result");
}

ValueAt Body::branchValue(const Ast &n, Type *type, Value *destination) {
  if (!destination) return expression(n, type);
  if (n->kind == NodeKind::Block && n->text != "{}") return sequence(n, type, true, false, destination);
  LocalConstruction placement{n.get(), type, nullptr, destination};
  llvm::SaveAndRestore target(localConstruction, &placement);
  // A bare return is an exiting edge. No field of this branch has been
  // constructed yet, so it may start its own construction in the return slot.
  llvm::SaveAndRestore returning(constructingReturn,
      constructingReturn && !(n->kind == NodeKind::Return && destination == returnDestination));
  return expression(n, type);
}

void Body::mergeConstructedBranch(ValueAt &merged, ValueAt value, Value *destination, Span span) {
  if (!value.constructedInPlace || value.address != destination)
    fail(span, "immovable branch must construct in the final slot", "E290");
  if (!merged.type) {
    merged = value;
    return;
  }
  const bool sameAllocations = merged.ownedAllocations == value.ownedAllocations ||
      (merged.ownedAllocations && value.ownedAllocations && *merged.ownedAllocations == *value.ownedAllocations);
  if (storedBorrow(merged) != storedBorrow(value) || !sameAllocations)
    fail(span, "immovable branches have incompatible tracked ownership or address origins", "E290");
  merged.temporaryBorrow |= value.temporaryBorrow;
}

ValueAt Body::conditional(const Ast &n, Type *expected) {
  auto c = expression(n->children[0], p.boolTy);
  if (c.type == p.neverTy) return c;
  auto yes = n->children[1], no = n->children[2];
  if (!no && expected && expected != p.voidTy &&
      !(expected->kind == Kind::Result && expected->parts[0] == p.voidTy))
    fail(n->span, "if used as a value requires else");
  auto *t = no ? expected : p.voidTy;
  if (!t && no) {
    auto *a = branchHint(yes), *b = branchHint(no);
    if (!a || !b || a == b) t = a ? a : b;
  }
  auto *destination = branchDestination(n, t);
  ValueAt constructed;
  auto *aBlock = block("if.then"), *bBlock = block("if.else"), *end = block("if.end");
  ir.CreateCondBr(read(c, n->span), aBlock, bBlock);
  const auto initial = initialized;
  std::vector<BindingStates> states;
  std::vector<std::pair<Value *, BasicBlock *>> edges;
  bool temporaryBorrow = false;
  Borrow origin{};
  bool borrowPayload = false;
  auto arm = [&](BasicBlock *target, const Ast &body) {
    ir.SetInsertPoint(target);
    merge({initial}, initial.size());
    enter();
    auto v = body ? branchValue(body, t == p.voidTy ? nullptr : t, destination) : voidValue();
    if (!live()) {
      leave();
      return;
    }
    if (t == p.voidTy) {
      if (v.type->kind == Kind::Result) fail(body->span, "unused error result", "E231");
      if (p.drops(v.type) && !v.borrowed) drop(v.type, asPointer(v, body->span).value);
      v = voidValue();
    }
    if (!t) t = v.type;
    v = coerce(v, t, body ? body->span : n->span);
    temporaryBorrow |= v.temporaryBorrow;
    const auto span = body ? body->span : n->span;
    if (destination) mergeConstructedBranch(constructed, v, destination, span);
    else mergeValueBorrow(origin, borrowPayload, v, n->span);
    auto *value = destination ? nullptr : read(v, span);
    leave();
    states.push_back(initialized);
    edges.emplace_back(value, ir.GetInsertBlock());
    ir.CreateBr(end);
  };
  arm(aBlock, yes);
  arm(bBlock, no);
  ir.SetInsertPoint(end);
  if (edges.empty()) {
    ir.CreateUnreachable();
    return neverValue();
  }
  merge(states, initial.size());
  if (destination) {
    localConstruction->address = destination;
    return constructed;
  }
  if (t == p.voidTy) return voidValue();
  auto *phi = ir.CreatePHI(p.storage(t), edges.size());
  for (auto [value, from] : edges)
    phi->addIncoming(value, from);
  return trackView({t, phi, nullptr, false, -1, false, temporaryBorrow, origin,
                    (p.hasReference(t) || p.wrappedReadonlyView(t)) && !borrowPayload}, n->span);
}

void Body::statement(const Ast &n) {
  setDebug(n->span);
  if (n->kind == NodeKind::Binding && n->text == "comptime" && !n->children.empty()) {
    auto *type = n->type ? parseType(n->type) : nullptr;
    auto [ct, value] = p.evaluate(n->children[0], lexicalFile(), type, generics, visibleConstants(), this);
    bindConstant(n->names[0], ct, value, n->span);
    if (!n->type) hintBinding(n->bindingSpans[0], ct);
    return;
  }
  const auto bindingScope = scopes.size() - 1;
  enter();
  auto previous = std::exchange(temporaryScope, scopes.size() - 1);
  statementContents(n, bindingScope);
  leave();
  temporaryScope = previous;
}

void Body::statementContents(const Ast &n, std::size_t bindingScope) {
  if (n->kind == NodeKind::Drop) {
    const int id = findLocal(n->text);
    if (id >= 0 && locals[id].runtimeOnly)
      fail(n->span, "compile-time evaluation cannot drop runtime binding '" + n->text + "'", "E220");
    if (id < 0 || locals[id].constant || locals[id].lambdaCapture >= 0 || locals[id].deferOuter >= 0)
      fail(n->span, "drop requires a local binding or parameter owned by this scope", "E230");
    const auto &local = locals[id];
    indexSymbol(n->bindingSpans.front(), local.declaration);
    if (initialized[id].mayHaveEnded())
      fail(n->span, "cannot drop a binding whose lifetime has already ended", "E230");
    if (!initialized[id])
      fail(n->span, "drop requires a binding initialized on every incoming path", "E230");
    if (!local.reference) {
      checkRootAccess(id, {id}, true, n->span);
      for (const auto &scope : scopes)
        for (auto loan : scope)
          if (initialized[loan] && locals[loan].deferredLoan && locals[loan].origin.protects(id))
            fail(n->span, "cannot drop storage still needed by a deferred cleanup", "E230");
      dropLocal(id);
    }
    initialized[id].life = BindingState::Life::Ended;
    if (local.debug) debugValue(id, false);
    return;
  }
  if (n->kind == NodeKind::Yield) {
    if (!generatorItem)
      fail(n->span, "yield is only allowed in a generator body, outside deferred cleanup and nested functions", "E231");
    suspendGenerator(n);
    return;
  }
  if (n->kind == NodeKind::Defer) {
    if (evaluating) fail(n->span, "defer is unavailable at compile time", "E220");
    DeferRegistration registration{bindingScope};
    const auto &action = n->children.front();
    if (action->kind == NodeKind::Block) {
      registerDeferBlock(action, n->span, registration);
      return;
    }
    llvm::SaveAndRestore guard(registeringDefer, true);
    auto value = call(action, nullptr, &registration);
    if (!registration.completed && value.type != p.neverTy)
      fail(n->span, "defer currently requires an ordinary void function or method call", "E290");
    return;
  }
  if (n->kind == NodeKind::Binding && (n->text == "ref" || n->text == "ref#")) {
    const auto &target = n->children.front();
    auto location = [&] {
      llvm::SaveAndRestore guard(bindingAlias, true);
      llvm::SaveAndRestore access(writablePath, n->text == "ref#" ? static_cast<const Node *>(target.get()) : nullptr);
      return expression(target);
    }();
    if (!live()) return;
    if (location.temporaryBorrow)
      fail(target->span, "borrow from a temporary cannot escape this expression", "E230");
    if (!location.address)
      fail(target->span, "a ref binding requires an existing storage location", "E230");
    const bool writable = n->text == "ref#";
    if (writable && !location.writable)
      fail(target->span, "ref# requires a writable location", "E230");
    requireInit(location, target->span);
    if (location.local >= 0 && !locals[location.local].reference &&
        location.address == locals[location.local].slot)
      location.origin = {location.local};
    else if (location.origin.root < 0)
      location.origin.root = location.local;
    location.origin.raw = false;
    checkAccess(location, writable, target->span);
    trackSubposition(location.origin);
    auto *reference = p.reference(location.type, !writable);
    auto id = bind(n->names.front(), reference, writable, location.address, n->span, bindingScope);
    locals[id].fixedAlias = true;
    indexLocal(id, n->bindingSpans.front());
    recordBorrow(id, {reference, location.address, nullptr, false, -1, false, false, location.origin}, target->span);
    hintBinding(n->bindingSpans.front(), location.type, EditorHints::BindingKind::Local);
    debugLocal(id, n->span);
    return;
  }
  if (n->kind == NodeKind::Binding) {
    auto *t = n->type ? parseType(n->type) : nullptr;
    bool writable = n->text != "const" && n->text != "comptime";
    if (n->text == "var" && t && n->names.size() > 1 && n->children.empty() && !n->tail) {
      p.ensureSized(t, n->span);
      for (unsigned i = 0; i < n->names.size(); ++i) {
        auto id = bind(n->names[i], t, true, nullptr, n->bindingSpans[i], bindingScope);
        indexLocal(id, n->bindingSpans[i]);
        debugLocal(id, n->bindingSpans[i]);
      }
      return;
    }
    ValueAt v{t};
    Value *constructedAddress = nullptr;
    if (!n->children.empty()) {
      const auto &init = n->children[0];
      if (t && t->kind == Kind::Reference) {
        llvm::SaveAndRestore guard(explicitBorrowDepth, explicitBorrowDepth + 1);
        auto id = init->kind == NodeKind::Name ? findLocal(init->text) : -1;
        if (id >= 0 && locals[id].reference)
          v = referenceName(id, init->span);
        else if (init->kind == NodeKind::If || init->kind == NodeKind::Switch)
          v = expression(init, t);
        else
          v = expression(init);
        if (v.type == p.neverTy) return;
        v = borrow(v, t, init->span, false);
      } else {
        // Scope the destination to this exact initializer; a smaller
        // constructor nested in one of its arguments must not adopt it.
        LocalConstruction placement{init.get(), t};
        const bool namedRuntimeBinding = !generatorItem && n->text != "comptime" && !evaluating &&
                                         !n->tail && n->names.size() == 1 && n->names[0] != "_";
        llvm::SaveAndRestore place(localConstruction, namedRuntimeBinding ? &placement : nullptr);
        v = expression(init, t);
        constructedAddress = placement.address;
      }
      if (v.type == p.neverTy) return;
    }
    if (deferredCleanup && v.type->kind == Kind::Result)
      fail(n->span, "deferred cleanup must handle the error before binding the success value", "E231");
    p.ensureSized(v.type, n->span);
    if (!n->tail && n->names.size() == 1) {
      if (n->names[0] == "_") {
        if (v.type->kind == Kind::Result) fail(n->span, "unused error result", "E231");
        if (p.drops(v.type) && !v.borrowed) drop(v.type, asPointer(v, n->span).value);
        return;
      }
      rejectTemporaryBorrow(v, n->span);
      auto *initial = !constructedAddress && (v.value || v.address) ? read(v, n->span) : nullptr;
      auto id = bind(n->names[0], v.type, writable, initial, n->span, bindingScope, constructedAddress);
      indexLocal(id, n->bindingSpans[0]);
      recordBorrow(id, v, n->span);
      if (v.ownedAllocations) {
        initialized[id].ownedAllocations = v.ownedAllocations;
      } else if (v.type->kind == Kind::Box && initialized[id] && loops.empty() && !generatorItem) {
        // A stable owned binding gives an identity to a Box first observed
        // here. Do not conflate allocations from different loop iterations.
        const int allocation = borrowSlot(p.voidTy, bindingScope);
        locals[allocation].allocationIdentity = true;
        // This ID has no source binding or initialized storage slot.
        // Only a definite Invalidated state is significant to address checks.
        initialized[allocation] = false;
        initialized[id].ownedAllocations = std::make_shared<const std::vector<int>>(1, allocation);
      }
      if (!writable && !n->children.empty()) {
        locals[id].staticReadonlyView = hasStaticReadonlyView(v);
        if (generatorItem && p.generatorBorrowed(v.type, n->span))
          locals[id].staticGeneratorView = generatorStaticView(v, n->span);
      }
      debugLocal(id, n->span);
      if (!n->type)
        hintBinding(n->bindingSpans[0], locals[id].reference ? locals[id].reference : locals[id].type,
                    n->text == ":=" ? EditorHints::BindingKind::Short : EditorHints::BindingKind::Local);
      return;
    }
    // The explicit tuple declaration retains its shape. Existing short
    // destructuring uses the same leaf construction/cleanup path.
    auto bindElement = [&](std::string_view key, Span span, ValueAt element) {
      if (key == "_") {
        if (!element.borrowed && p.drops(element.type)) drop(element.type, asPointer(element, span).value);
        return;
      }
      rejectTemporaryBorrow(element, span);
      auto id = bind(std::string(key), element.type, writable, read(element, span), span, bindingScope);
      indexLocal(id, span);
      recordBorrow(id, element, span);
      debugLocal(id, span);
      hintBinding(span, element.type, n->text == ":=" ? EditorHints::BindingKind::Short
                                                      : EditorHints::BindingKind::Local);
    };
    if (n->tail) {
      auto destructure = [&](auto &&self, const Ast &pattern, ValueAt subject) -> void {
        if (pattern->kind == NodeKind::PatternTuple) {
          if (subject.type->kind != Kind::Tuple || subject.type->parts.size() != pattern->children.size())
            fail(pattern->span, "tuple pattern has the wrong type or arity", "E201");
          for (unsigned i = 0; i < pattern->children.size(); ++i)
            self(self, pattern->children[i], payload(subject, i, subject.type->parts[i]));
        } else {
          bindElement(pattern->kind == NodeKind::PatternAny ? "_" : pattern->text, pattern->span, subject);
        }
      };
      destructure(destructure, n->tail, v);
    } else {
      if (v.type->kind != Kind::Tuple || v.type->parts.size() != n->names.size())
        fail(n->span, "destructuring requires a tuple of matching arity");
      for (unsigned i = 0; i < n->names.size(); ++i)
        bindElement(n->names[i], n->bindingSpans[i], payload(v, i, v.type->parts[i]));
    }
    return;
  }
  if (n->kind == NodeKind::Assign) {
    auto l = place(n->children[0]);
    if (l.type == p.neverTy) return;
    rejectViewEscape(l, n->span);
    if (!l.writable) fail(n->span, "assignment requires a writable location");
    bool whole = l.local >= 0 && !locals[l.local].refCapture && !receiverField(l.local) &&
                 locals[l.local].slot == l.address;
    if (whole && std::ranges::find(initializingBindings, l.local) != initializingBindings.end())
      fail(n->span, "cannot assign to a binding while its aggregate is being initialized", "E230");
    if (!whole || initialized[l.local]) checkAccess(l, true, n->span);
    if (p.hasReference(l.type)) fail(n->span, "assignment cannot replace reference storage", "E230");
    if (!whole) requireInit(l, n->span);
    const auto &op = n->text;
    BasicBlock *samePosition = nullptr;
    BindingStates unchanged;
    auto comparePositions = [&](ValueAt source) {
      if ((whole && !initialized[l.local]) ||
          (isa<AllocaInst>(l.address) && isa<AllocaInst>(source.address)) ||
          !l.address->getType()->isPointerTy() || !source.address->getType()->isPointerTy() ||
          p.module->getDataLayout().getTypeAllocSize(p.storage(l.type)).isZero())
        return;
      unchanged = initialized;
      samePosition = block("assign.done");
      auto *replace = block("assign.replace");
      ir.CreateCondBr(ir.CreateICmpEQ(l.address, source.address), samePosition, replace);
      ir.SetInsertPoint(replace);
    };
    ValueAt value;
    if (op == "=") {
      const auto &rhs = n->children[1];
      const bool aggregate = rhs->kind == NodeKind::Fields ||
                             (rhs->kind == NodeKind::Block && rhs->text == "{}");
      const bool fresh = whole && initialized[l.local].uninitialized() && !locals[l.local].reference &&
                         !locals[l.local].fixedAlias && !patternBorrows.contains(l.local);
      if (!p.movable(l.type) && (aggregate || !p.copyable(l.type)) && !fresh)
        fail(n->span, "cannot replace an immovable value that may already be initialized", "E230");
      if (rhs->kind == NodeKind::Move && rhs->children.front()->kind == NodeKind::Name) {
        const auto &source = rhs->children.front();
        const int id = findLocal(source->text);
        if (id >= 0 && locals[id].type == l.type) {
          auto from = name(source);
          if (from.address == l.address || (p.validMoveParameter(l.type) && !locals[id].refCapture)) {
            verifyOwnedTransfer(id, from, rhs->span);
            if (!p.validMoveParameter(l.type))
              fail(rhs->span, "self move requires a movable owning binding", "E230");
            if (from.address == l.address) return;
            comparePositions(from);
          }
        }
      }
      const bool loopCarried = fresh && std::ranges::any_of(loops, [&](const Loop &loop) {
        return locals[l.local].scope < loop.depth;
      });
      const bool repeatedHeader = fresh && repeatedHeaderScope &&
                                  locals[l.local].scope < *repeatedHeaderScope;
      // Keep replacement transactional. An empty owning slot can be used
      // immediately, but a movable loop-carried slot may be live on reentry.
      // Expressions that can construct in place opt in through placement.
      // Other expressions keep the ordinary assignment path.
      const bool pinned = p.inPlaceReturnObject(l.type) == l.type;
      if (((aggregate && l.type->kind == Kind::Class) || pinned) && fresh && !evaluating &&
          !repeatedHeader && (!loopCarried || pinned)) {
        LocalConstruction placement{rhs.get(), l.type, nullptr, l.address};
        llvm::SaveAndRestore target(localConstruction, &placement);
        initializingBindings.push_back(l.local);
        value = expression(rhs, l.type);
        initializingBindings.pop_back();
        if (placement.address) {
          rejectViewEscape(value, n->span);
          rejectTemporaryBorrow(value, n->span);
          invalidateSubpositions(l, n->span);
          setAlive(l.local, true);
          initialized[l.local].ownedAllocations = value.ownedAllocations;
          recordBorrow(l.local, value, n->span);
          for (auto &loop : loops)
            if (locals[l.local].scope < loop.depth) loop.directInitializations.try_emplace(l.local, rhs->span);
          return;
        }
      } else {
        value = expression(rhs, l.type);
      }
      if (!samePosition && value.type == l.type && value.borrowed && value.address) {
        requireInit(value, rhs->span);
        checkAccess(value, false, rhs->span);
        if (!p.copyable(l.type))
          fail(rhs->span, "cannot copy value of type '" + l.type->name + "'", "E230");
        if (value.address == l.address) return;
        if (p.drops(l.type) || p.customCopy(l.type)) comparePositions(value);
      }
    } else {
      auto *old = read(l, n->span, false);
      std::string bin = op == "++" ? "+" : op == "--" ? "-" : op.substr(0, op.size() - 1);
      bool shift = bin.starts_with("<<") || bin == ">>";
      ValueAt rhs;
      if (n->children.size() == 1) {
        if (l.type->kind != Kind::Int) {
          auto message = "update requires an integer, found '" + l.type->name + "'";
          if (l.type->kind == Kind::Pointer)
            message += l.type->readOnly ? "; the pointed-to value is read-only"
                                       : "; use (*pointer)++ or bind the pointee with &name := pointer";
          fail(n->span, message);
        }
        rhs = {l.type, ConstantInt::get(l.type->ir, 1)};
      } else
        rhs = expression(n->children[1], shift ? nullptr : l.type);
      value = operate(bin, {l.type, old}, rhs, n->span);
    }
    if (value.type == p.neverTy) return;
    rejectViewEscape(value, n->span);
    rejectTemporaryBorrow(value, n->span);
    auto *r = read(value, n->span);
    Borrow addressPayload;
    if (l.type->kind == Kind::Pointer || isDirectOrWrappedStorageView(l.type) || addressWrapperPayload(l.type) ||
        (isFixedAddressAggregate(l.type) && (!value.borrowed || !p.customCopy(l.type))))
      addressPayload = storedBorrow(value);
    if (!whole) {
      requireInit(l, n->span);
      checkAccess(l, true, n->span);
    }
    if (!whole) {
      if (l.origin.root >= 0) {
        // Fixed aggregate payloads live in the flow state. Update the
        // affected path after committing the store, not while evaluating it.
        if (!tracksAddressPayload(l.origin.root)) locals[l.origin.root].origin.elements.reset();
        if (!l.origin.independentHeap) initialized[l.origin.root].ownedAllocations.reset();
      }
      forgetExposedBorrowContents();
    }
    invalidateSubpositions(l, n->span);
    if (p.drops(l.type)) invalidateOwnedAddresses(l);
    if (whole)
      dropLocal(l.local);
    else
      drop(l.type, l.address);
    if (l.type != p.voidTy) ir.CreateStore(r, l.address);
    if (whole) {
      setAlive(l.local, true);
      initialized[l.local].ownedAllocations = value.ownedAllocations;
    }
    const bool fixed = l.local >= 0 && locals[l.local].fixedAlias;
    int storage = whole && !fixed ? l.local : -1;
    if (fixed && l.origin.root >= 0 && !l.origin.alternatives && l.origin.fields.empty() &&
        locals[l.origin.root].slot == l.address && locals[l.origin.root].type == l.type)
      storage = l.origin.root;
    if (storage >= 0 && (l.type->kind == Kind::Pointer ||
                         (isFixedAddressAggregate(l.type) && tracksAddressPayload(storage)))) {
      const bool known = l.type->kind == Kind::Pointer ? addressPayload.raw : addressPayload.elements != nullptr;
      setBindingOrigin(storage, known && !locals[storage].addressExposed ? std::move(addressPayload) : Borrow{});
    } else if (storage < 0 && (!whole || fixed)) {
      const auto &origin = l.origin;
      auto update = [&](int root) {
        if (root < 0 || !tracksAddressPayload(root) || !isFixedAddressAggregate(locals[root].type)) return;
        if (origin.alternatives || origin.captures || origin.independentHeap || locals[root].addressExposed) {
          setBindingOrigin(root, {});
          return;
        }
        auto path = ArrayRef<unsigned>(origin.fields);
        if (!origin.canProjectFields) {
          // An opaque array index may touch any element of that array,
          // but not a sibling of the array in its enclosing aggregate.
          const auto unknown = std::ranges::find(path, std::numeric_limits<unsigned>::max());
          if (unknown != path.end()) path = path.take_front(unknown - path.begin());
          setBindingOrigin(root, replaceAddressElement(bindingOrigin(root), path, {}));
        } else {
          setBindingOrigin(root, replaceAddressElement(bindingOrigin(root), path, addressPayload));
        }
      };
      update(origin.root);
      if (origin.alternatives)
        for (int alternative : *origin.alternatives) update(alternative);
    } else if (whole && (carriesBorrow(l.type) || l.type->kind == Kind::Class)) {
      locals[l.local].origin = {};
    }
    if (samePosition) {
      ir.CreateBr(samePosition);
      ir.SetInsertPoint(samePosition);
      merge({unchanged, initialized}, unchanged.size());
    }
    return;
  }
  Type *expected = nullptr;
  if ((n->kind == NodeKind::If && !n->children[2]) || n->kind == NodeKind::Switch) expected = p.voidTy;
  auto v = expression(n, expected);
  if (v.type->kind == Kind::Result) fail(n->span, "unused error result; use ! or catch", "E231");
  if (live()) {
    if (p.drops(v.type) && !v.borrowed)
      drop(v.type, asPointer(v, n->span).value);
    else if (v.address)
      requireInit(v, n->span);
  }
}

ValueAt Body::sequence(const Ast &n, Type *expected, bool scoped, bool functionBody, Value *finalAddress) {
  if (scoped) enter();
  for (const auto &s : n->children) {
    if (!live()) break;
    llvm::SaveAndRestore returning(constructingReturn,
        constructingReturn && !(finalAddress && finalAddress == returnDestination));
    statement(s);
  }
  ValueAt v = neverValue();
  if (live()) {
    if (n->tail && finalAddress) {
      LocalConstruction placement{n->tail.get(), expected, nullptr, finalAddress};
      llvm::SaveAndRestore target(localConstruction, &placement);
      v = expression(n->tail, expected);
      if (live() && (!v.constructedInPlace || placement.address != finalAddress))
        fail(n->tail->span, "immovable branch must construct in the final slot", "E290");
    } else if (n->tail) {
      v = functionBody ? returnExpression(n->tail) : expression(n->tail, expected);
    } else {
      v = coerce(voidValue(), expected, n->span);
    }
    if (live() && scoped && v.address && !finalAddress) {
      const auto tailSpan = n->tail ? n->tail->span : n->span;
      v = {v.type, read(v, tailSpan), nullptr, false, -1, false, v.temporaryBorrow, v.origin, v.noPayload};
    }
  }
  if (scoped) {
    leave();
    if (live()) return trackView(v, n->span);
  }
  return v;
}

ValueAt Body::packLoop(const Ast &n, const std::vector<std::string> &elements) {
  if (elements.empty()) return voidValue();
  const auto size = initialized.size();
  auto *end = block("pack.end");
  std::vector<BindingStates> exits;
  for (const auto &element : elements) {
    if (!live()) break;
    auto *next = block("pack.next");
    loops.push_back({end, next, scopes.size(), {}, {}, n->text, {}});
    enter();
    auto item = std::make_shared<Node>();
    item->kind = NodeKind::Name;
    item->text = element;
    item->span = n->children[0]->span;
    if (n->comptimeIteration) {
      const auto id = findLocal(element);
      if (id < 0) fail(n->span, "pack element is outside its specialization", "E230");
      packAliases.push_back({scopes.size() - 1, n->names.front(), id});
    } else {
      auto binding = std::make_shared<Node>();
      binding->kind = NodeKind::Binding;
      binding->span = n->span;
      binding->names = n->names;
      binding->bindingSpans = n->bindingSpans;
      binding->text = n->iterationBinding == IterationBinding::Shared ? "ref"
          : n->iterationBinding == IterationBinding::Exclusive ? "ref#"
          : n->names.size() == 1 ? "var" : ":=";
      binding->children = {item};
      statement(binding);
    }
    auto v = sequence(n->children[1], nullptr, false);
    if (live()) {
      if (v.type->kind == Kind::Result) fail(n->span, "unused error result", "E231");
      if (p.drops(v.type) && !v.borrowed) drop(v.type, asPointer(v, n->span).value);
    }
    if (n->comptimeIteration) packAliases.pop_back();
    leave();
    auto current = std::move(loops.back());
    loops.pop_back();
    exits.insert(exits.end(), current.breaks.begin(), current.breaks.end());
    if (live()) {
      current.continues.push_back(initialized);
      ir.CreateBr(next);
    }
    ir.SetInsertPoint(next);
    if (current.continues.empty()) {
      ir.CreateUnreachable();
      break;
    }
    merge(current.continues, size);
  }
  if (live()) {
    exits.push_back(initialized);
    ir.CreateBr(end);
  }
  ir.SetInsertPoint(end);
  if (exits.empty()) {
    ir.CreateUnreachable();
    return neverValue();
  }
  merge(exits, size);
  return voidValue();
}

ValueAt Body::loop(const Ast &n) {
  if (n->kind == NodeKind::ForIn && n->children[0]->kind == NodeKind::Name)
    if (const auto *elements = packElements(n->children[0]->text)) return packLoop(n, *elements);
  if (n->comptimeIteration) fail(n->span, "comptime for requires a value pack", "E230");
  enter();
  const bool each = n->kind == NodeKind::ForIn;
  const bool borrowing = n->iterationBinding != IterationBinding::Value;
  const bool exclusive = n->iterationBinding == IterationBinding::Exclusive;
  Ast condition, step, body;
  ValueAt start, last, array, iterator, nextItem;
  Borrow iterationSource{};
  Ast nextCall;
  bool closed = false, enumerate = false, ordinarySlice = false;
  Type *element = nullptr;
  AllocaInst *indexSlot = nullptr;
  Value *arrayPtr = nullptr, *length = nullptr;
  if (each) {
    body = n->children[1];
    auto range = n->children[0];
    if (borrowing) {
      // A numeric range supplies synthesized values, never element slots.
      if (range->kind == NodeKind::Binary && (range->text == ".." || range->text == "..="))
        fail(range->span, "reference iteration requires an existing fixed array or slice position", "E230");
      array = expression(range);
      if (!live()) {
        leave();
        return neverValue();
      }
      requireInit(array, range->span);
      // A computed ordinary slice is just a descriptor for existing
      // elements, not a temporary array whose slots become aliases.
      if (array.type->kind == Kind::Slice && array.origin.checkedView &&
          range->kind != NodeKind::Name)
        fail(range->span, "reference iteration requires a named checked readonly slice", "E230");
      if (array.type->kind == Kind::Slice && array.temporaryBorrow)
        fail(range->span, "slice owner must outlive the loop", "E230");
      if (array.type->kind == Kind::Slice && array.origin.checkedView &&
          p.readonlyView(array.type) && array.origin.root >= 0 && !array.origin.raw &&
          array.local >= 0 && !array.temporaryBorrow &&
          (!locals[array.local].refCapture ||
           (array.origin.root == array.local && locals[array.local].reference &&
            locals[array.local].reference->readOnly))) {
        if (exclusive)
          fail(range->span, "cannot iterate a checked readonly slice with ref#", "E230");
        // Read the checked descriptor while its proof is live. Keep every
        // possible storage owner pinned for the entire loop, including
        // between iterations and when the descriptor itself is a parameter.
        auto *pair = read(array, range->span);
        iterationSource = array.origin;
        pinBorrow(array, range->span, scopes.size() - 1);
        arrayPtr = ir.CreateExtractValue(pair, 0);
        length = ir.CreateExtractValue(pair, 1);
      } else if (array.type->kind == Kind::Slice && !array.origin.checkedView && !array.temporaryBorrow) {
        if (exclusive && array.type->readOnly)
          fail(range->span, "cannot iterate a read-only slice with ref#", "E230");
        auto *pair = read(array, range->span);
        ordinarySlice = true;
        iterationSource = array.origin;
        requireSubposition(iterationSource, range->span);
        if (iterationSource.raw && iterationSource.root >= 0)
          checkRootAccess(iterationSource.root, iterationSource, false, range->span);
        arrayPtr = ir.CreateExtractValue(pair, 0);
        length = ir.CreateExtractValue(pair, 1);
      } else {
        if (array.type->kind != Kind::Array || !array.address || array.temporaryBorrow ||
            carriesBorrow(array.type))
          fail(range->span, "reference iteration requires an existing fixed array without borrowed elements "
                            "or a checked readonly slice", "E230");
        if (exclusive && !array.writable)
          fail(range->span, "cannot iterate a read-only array with ref#", "E230");
        // Use the same storage identity as a fixed ref binding. A projected
        // field, a caller's pointer target or global storage need not be a
        // complete tracked local; the evaluated address is the actual place.
        if (array.local >= 0 && !locals[array.local].reference &&
            array.address == locals[array.local].slot)
          array.origin = {array.local};
        else if (array.origin.root < 0)
          array.origin.root = array.local;
        checkAccess(array, exclusive, range->span);
        iterationSource = array.origin;
        // Track the enclosing array projection before the dynamic element
        // loses precision, so replacing an enclosing owner still invalidates
        // aliases even though the element index is not statically known.
        if (iterationSource.subposition < 0 && !iterationSource.fields.empty())
          trackSubposition(iterationSource);
        // The index varies at runtime: preserve the enclosing projection
        // and known invalidation identities, but do not claim a more
        // precise field path for subsequent selectors on the element.
        iterationSource.canProjectFields = false;
        arrayPtr = array.address;
        length = ConstantInt::get(p.sizeTy->ir, array.type->count);
      }
      element = array.type->parts[0];
      if (element == p.voidTy || element == p.neverTy)
        fail(range->span, "reference iteration requires an object element type", "E230");
      start = {p.sizeTy, ConstantInt::get(p.sizeTy->ir, 0)};
      last = {p.sizeTy, length};
    } else if (range->kind == NodeKind::Binary && (range->text == ".." || range->text == "..=")) {
      if (n->names.size() != 1) fail(n->span, "range loop binds one variable");
      closed = range->text == "..=";
      auto *t = hint(range->children[1]);
      start = expression(range->children[0],
                         mathInteger(range->children[0]) && t && t->kind == Kind::Int ? t : nullptr);
      if (start.type != p.neverTy) {
        start = {start.type, read(start, n->span)};
        last = expression(range->children[1], start.type);
        if (last.type != p.neverTy) last = {last.type, read(last, n->span)};
      }
      if (!live()) {
        leave();
        return neverValue();
      }
      if (start.type->kind != Kind::Int) fail(n->span, "range bounds must have the same integer type");
      element = start.type;
    } else {
      if (range->kind == NodeKind::Call && path(range->children[0]) == "enumerate" &&
          range->children.size() == 2 && findLocal("enumerate") < 0 &&
          p.resolve(lexicalFile(), "enumerate", n->span).empty()) {
        enumerate = true;
        range = range->children[1];
      }
      array = expression(range);
      if (!live()) {
        leave();
        return neverValue();
      }
      if (array.type->kind == Kind::Generator && array.address && array.borrowed)
        fail(range->span, "iteration owns its generator; use move(g) or manually call g.next#()", "E230");
      if (array.type->kind == Kind::Class || array.type->kind == Kind::Generator) {
        auto call = std::make_shared<Node>();
        call->kind = NodeKind::Call;
        call->span = n->span;
        call->children = {nullptr};
        auto methods = p.methods(array.type, "iter", false);
        auto source = array;
        if (!methods.empty()) {
          if (!array.address && p.drops(array.type)) {
            int backing = bind(" <iterable>", array.type, true, read(array, n->span), n->span);
            array = {array.type, nullptr, locals[backing].slot, true, backing, true};
          }
          source = invoke(call, methods, {}, array, array.type);
        }
        if ((source.type->kind != Kind::Class && source.type->kind != Kind::Generator) ||
            p.methods(source.type, "next", false).empty())
          fail(n->span, "iterator requires a next() method returning ?Item");
        int i = bind(" <iterator>", source.type, true, read(source, n->span), n->span);
        // Keep an iterator's borrow live across the body and all loop back edges.
        recordBorrow(i, source, n->span);
        iterator = {source.type, nullptr, locals[i].slot, true, i, true};
        nextCall = call;
        if (enumerate) {
          if (n->names.size() != 2) fail(n->span, "enumerate binds an index and an item");
          start = {p.sizeTy, ConstantInt::get(p.sizeTy->ir, 0)};
        }
      } else {
        if (array.type->kind == Kind::Box)
          fail(n->span, "iterating a Box payload requires explicit dereference", "E230");
        if (array.type->kind != Kind::Array && array.type->kind != Kind::Slice)
          fail(n->span, "iteration requires a range, array, slice or iterator");
        if (n->names.size() != (enumerate ? 2u : 1u))
          fail(n->span, "iteration binding count does not match item");
        if (!array.borrowed && p.drops(array.type)) {
          int i = bind(" <iterable>", array.type, false, read(array, n->span), n->span);
          array = {array.type, nullptr, locals[i].slot, false, i, true};
        }
        element = array.type->parts[0];
        start = {p.sizeTy, ConstantInt::get(p.sizeTy->ir, 0)};
        if (array.type->kind == Kind::Array) {
          arrayPtr = arrayStorage(array, n->span, scopes.size() - 1);
          length = ConstantInt::get(p.sizeTy->ir, array.type->count);
        } else {
          auto *pair = read(array, n->span);
          arrayPtr = ir.CreateExtractValue(pair, 0);
          length = ir.CreateExtractValue(pair, 1);
        }
        last = {p.sizeTy, length};
      }
    }
    if (!iterator.type || enumerate) {
      indexSlot = slot(start.type, "iteration.index");
      ir.CreateStore(start.value, indexSlot);
    }
  } else {
    if (n->children[0]) statement(n->children[0]);
    if (!live()) {
      leave();
      return neverValue();
    }
    condition = n->children[1];
    step = n->children[2];
    body = n->children[3];
  }
  const auto *first = each && !iterator.type ? dyn_cast<ConstantInt>(start.value) : nullptr;
  const auto *limit = each && !iterator.type ? dyn_cast<ConstantInt>(last.value) : nullptr;
  bool bodyCanRun = true;
  bool singleIteration = false;
  if (first && limit) {
    const auto &a = first->getValue();
    const auto &b = limit->getValue();
    bodyCanRun = (start.type->sign ? a.slt(b) : a.ult(b)) || (closed && a == b);
    singleIteration = bodyCanRun && (closed ? a == b : (b - a).isOne());
  }
  auto *header = block("loop.test"), *iteration = block("loop.body"), *next = block("loop.next"),
       *end = block("loop.end");
  ir.CreateBr(header);
  ir.SetInsertPoint(header);
  const auto entryState = initialized;
  // A raw address retained by a back edge may have been changed or invalidated in the preceding iteration.
  if (!singleIteration) {
    for (std::size_t i = 0; i < locals.size(); ++i) {
      const auto &origin = bindingOrigin(i);
      if (((origin.rawSources || (isFixedAddressAggregate(locals[i].type) && origin.elements)) &&
           locals[i].writable) ||
          (origin.raw && origin.root >= 0 &&
           (locals[i].writable || p.drops(locals[origin.root].type))))
        setBindingOrigin(i, {});
    }
  }
  auto initial = initialized;
  std::vector<BindingStates> exits;
  bool headerCanExit = false;
  Value *counter = nullptr;
  if (iterator.type) {
    nextItem = invoke(nextCall, p.methods(iterator.type, "next", false), {}, iterator, iterator.type);
    if (nextItem.type->kind != Kind::Optional) fail(n->span, "iterator next() must return ?Item");
    element = nextItem.type->parts[0];
    ir.CreateCondBr(ir.CreateExtractValue(read(nextItem, n->span), 0), iteration, end);
    exits.push_back(initialized);
    headerCanExit = true;
  } else if (each) {
    counter = ir.CreateLoad(start.type->ir, indexSlot);
    auto *test =
        binaryNumber(ir, closed ? "<=" : "<", counter, last.value, start.type->sign, start.type->sign);
    ir.CreateCondBr(test, iteration, end);
    headerCanExit = true;
    // The first test uses the evaluated starting bound, not the loop's
    // conservative back-edge state. Keep the entry state only if the
    // iteration may be empty, and keep the later header exit separately.
    if (!first || !limit || !bodyCanRun) exits.push_back(entryState);
  } else if (condition) {
    llvm::SaveAndRestore headerScope(repeatedHeaderScope,
                                    std::optional{repeatedHeaderScope.value_or(scopes.size())});
    enter();
    auto previous = std::exchange(temporaryScope, scopes.size() - 1);
    auto v = expression(condition, p.boolTy);
    auto *test = live() ? read(v, n->span) : nullptr;
    leave();
    temporaryScope = previous;
    if (live()) {
      ir.CreateCondBr(test, iteration, end);
      exits.push_back(initialized);
      headerCanExit = true;
    } else {
      for (auto *unused : {iteration, next, end})
        unused->eraseFromParent();
      leave();
      return neverValue();
    }
  } else
    ir.CreateBr(iteration);
  ir.SetInsertPoint(iteration);
  if (!n->text.empty() && std::ranges::any_of(loops, [&](const Loop &loop) { return loop.label == n->text; }))
    fail(n->span, "duplicate active loop label '" + n->text + "'", "E110");
  loops.push_back({end, next, scopes.size(), {}, {}, n->text, {}});
  enter();
  auto bindIteration = [&](std::size_t index, ValueAt value) {
    auto id = bind(n->names[index], value.type, true, read(value, n->span), n->span);
    locals[id].fixedAlias = borrowing;
    indexLocal(id, n->bindingSpans[index]);
    recordBorrow(id, value, n->span);
    hintBinding(n->bindingSpans[index], locals[id].type, EditorHints::BindingKind::Loop);
  };
  if (iterator.type) {
    auto item = payload(nextItem, 1, element);
    auto bindItem = [&](std::size_t index, ValueAt value) {
      if (n->names[index] != "_")
        bindIteration(index, value);
      else if (p.drops(value.type))
        drop(value.type, asPointer(value, n->span).value);
    };
    if (enumerate) {
      counter = ir.CreateLoad(start.type->ir, indexSlot);
      bindItem(0, {p.sizeTy, counter});
      bindItem(1, item);
    } else if (n->names.size() == 1)
      bindItem(0, item);
    else {
      if (element->kind != Kind::Tuple || n->names.size() != element->parts.size())
        fail(n->span, "iteration bindings require a matching tuple item");
      for (unsigned i = 0; i < n->names.size(); ++i)
        bindItem(i, payload(item, i, element->parts[i]));
    }
  } else if (borrowing) {
    const bool slice = array.type->kind == Kind::Slice;
    auto *addr = slice ? ir.CreateGEP(p.storage(element), arrayPtr, counter)
                       : ir.CreateGEP(array.type->ir, arrayPtr, {ir.getInt32(0), counter});
    Borrow origin = iterationSource;
    if (!slice || ordinarySlice) {
      // Array storage and ordinary slice descriptors supply actual element
      // addresses. Bind the location directly, like a fixed ref declaration.
      // Unknown provenance does not make the loop binding its storage owner.
      origin.raw = false;
      if (slice) origin.untrackedSliceElement = origin.root < 0;
      bindIteration(0, {p.reference(element, !exclusive), addr, nullptr, false, -1, false,
                        false, std::move(origin)});
    } else {
      // Keep the storage proof and the legacy checked iteration-local lifetime.
      const auto iterationLifetime = pinBorrow({p.boolTy}, n->span, scopes.size() - 1);
      auto alternatives = origin.alternatives ? *origin.alternatives : std::vector<int>{};
      alternatives.push_back(iterationLifetime); // Fresh local IDs are monotonic.
      origin.alternatives = std::make_shared<const std::vector<int>>(std::move(alternatives));
      origin.checkedView = false;
      auto place = ValueAt{element, nullptr, addr, !slice && array.writable, -1, true, false, std::move(origin)};
      bindIteration(0, borrow(place, p.reference(element, !exclusive), n->bindingSpans[0], false));
    }
  } else if (each) {
    Value *item = counter;
    if (arrayPtr) {
      auto *addr = array.type->kind == Kind::Array
                       ? ir.CreateGEP(array.type->ir, arrayPtr, {ir.getInt32(0), counter})
                       : ir.CreateGEP(p.storage(element), arrayPtr, counter);
      item = read({element, nullptr, addr, false, -1, true}, n->span);
    }
    if (enumerate && n->names[0] != "_") bindIteration(0, {p.sizeTy, counter});
    if (n->names.back() != "_") {
      auto origin = array.type && p.hasReference(array.type) ? array.origin : Borrow{};
      bindIteration(n->names.size() - 1, {element, item, nullptr, false, -1, false, false, origin});
    }
    else if (p.drops(element))
      drop(element, asPointer({element, item}, n->span).value);
  }
  auto v = sequence(body, nullptr, false);
  if (live()) {
    if (v.type->kind == Kind::Result) fail(body->span, "unused error result", "E231");
    if (p.drops(v.type) && !v.borrowed) drop(v.type, asPointer(v, body->span).value);
  }
  leave();
  auto &current = loops.back();
  std::vector<BindingStates> backEdges;
  if (live()) {
    current.continues.push_back(initialized); // Continue paths carry state to the update.
    ir.CreateBr(next);
  }
  if (bodyCanRun) {
    backEdges = std::move(current.continues);
    exits.insert(exits.end(), current.breaks.begin(), current.breaks.end());
  }
  ir.SetInsertPoint(next);
  if (backEdges.empty())
    ir.CreateUnreachable();
  else {
    merge(backEdges, initial.size());
    if (each && (!iterator.type || enumerate)) {
      if (closed) {
        auto *increment = block("loop.increment");
        ir.CreateCondBr(ir.CreateICmpEQ(counter, last.value), end, increment);
        exits.push_back(initialized);
        ir.SetInsertPoint(increment);
      }
      auto *one = ConstantInt::get(start.type->ir, 1);
      auto *updated = enumerate ? binaryNumber(ir, "+", counter, one, false, false)
                                : ir.CreateAdd(counter, one);
      ir.CreateStore(updated, indexSlot);
    } else if (step)
      statement(step);
    if (live()) {
      if (!singleIteration) {
        for (const auto &[id, span] : loops.back().directInitializations)
          if (!initialized[id].uninitialized())
            fail(span, "loop back edge may reinitialize an immovable aggregate", "E230");
        for (std::size_t i = 0; i < initial.size(); ++i) {
          if (!initial[i].mayHaveEnded() && initialized[i].mayHaveEnded())
            fail(n->span, "loop back edge may reach a binding ended by drop: '" + locals[i].name + "'", "E230");
          if (initial[i] && !initialized[i])
            fail(n->span, "loop back edge may reach an uninitialized local '" + locals[i].name + "'", "E230");
        }
      }
      // A later header exit can follow this back edge. Preserve positions
      // acquired in an iteration, as well as any proved invalidations there.
      if (headerCanExit) exits.push_back(initialized);
      ir.CreateBr(header);
    }
  }
  loops.pop_back();
  ir.SetInsertPoint(end);
  if (exits.empty()) {
    ir.CreateUnreachable();
    leave();
    return neverValue();
  }
  merge(exits, initial.size());
  leave();
  return voidValue();
}

void Body::verifyOwnedTransfer(int id, ValueAt source, Span span) {
  requireInit(source, span);
  checkAccess(source, true, span);
  if (p.hasReference(source.type) && source.origin.root != id && !locals[id].reference)
    checkRootAccess(id, {id}, true, span);
  if (!source.writable)
    fail(span, "source cannot be moved: move requires a writable owning binding", "E230");
  if (patternBorrows.contains(id) || locals[id].refCapture || !p.movable(source.type))
    fail(span, "source cannot be moved", "E230");
}

ValueAt Body::takeOwnedLocal(int id, ValueAt source, Span span) {
  verifyOwnedTransfer(id, source, span);
  if (locals[id].captureFlag) closure->callableReceiver = ParameterMode::Move;
  ValueAt transferred{source.type, read(source, span, false), nullptr, false, -1, false,
                      source.temporaryBorrow, source.origin, source.noPayload};
  if (source.type->kind == Kind::Box) transferred.movedBoxFrom = id;
  transferred.ownedAllocations = initialized[id].ownedAllocations;
  invalidateSubpositions(source, span);
  if (p.drops(source.type) && id != consumedSelf) invalidateOwnedAddresses(source);
  setAlive(id, false);
  return transferred;
}

ValueAt Body::expression(const Ast &n, Type *expected) {
  setDebug(n->span);
  Type *literal = expected;
  while (literal && (literal->kind == Kind::Result || literal->kind == Kind::Optional))
    literal = literal->parts[0];
  if (auto number = mathInteger(n)) {
    auto *t = literal && literal->kind == Kind::Int ? literal : p.integer(32, true);
    if (!fits(*number, t->bits, t->sign))
      fail(n->span, "integer constant does not fit '" + t->name + "'", "E211");
    return coerce({t, ConstantInt::get(t->ir, number->sextOrTrunc(t->bits))}, expected, n->span);
  }
  ValueAt v;
  switch (n->kind) {
  case NodeKind::PackExpansion:
    fail(n->span, "pack expansion is only permitted as the final argument", "E230");
  case NodeKind::Argument:
    fail(n->span, "explicit '" + n->text + "' argument requires a matching parameter mode", "E230");
  case NodeKind::Name:
    // Borrow-mode locals can themselves contain scoped references. When the
    // expected type is the pointee, copy that value rather than its handle.
    if (int id = findLocal(n->text); id >= 0 && locals[id].reference && expected && p.hasReference(expected) &&
        locals[id].type != expected && locals[id].type != literal)
      v = referenceName(id, n->span);
    else
      v = name(n);
    break;
  case NodeKind::Number:
    v = numeric(n, literal);
    break;
  case NodeKind::Boolean:
    v = {p.boolTy, ir.getInt1(n->text == "true")};
    break;
  case NodeKind::Character: {
    std::size_t i = 0;
    v = {p.charTy, ir.getInt32(scalar(n->text, i, n->span))};
    break;
  }
  case NodeKind::Text: {
    auto *t = literal == p.viewTy ? p.viewTy : p.textTy;
    SmallVector<Constant *> fields{p.bytes(n->text), ConstantInt::get(p.sizeTy->ir, n->text.size())};
    if (t == p.textTy) fields.push_back(ConstantPointerNull::get(PointerType::getUnqual(p.context)));
    v = {t, ConstantStruct::get(cast<StructType>(t->ir), fields)};
    break;
  }
  case NodeKind::Null: {
    std::function<ValueAt(Type *)> missing = [&](Type *t) -> ValueAt {
      if (!t) fail(n->span, "null requires an expected optional type");
      if (t->kind == Kind::Optional) return {t, Constant::getNullValue(t->ir)};
      if (t->kind == Kind::Result) return wrap(t, missing(t->parts[0]).value, true);
      fail(n->span, "null requires an expected optional type");
    };
    return missing(expected);
  }
  case NodeKind::Block:
    if (n->text == "{}" && expected && expected->kind == Kind::Class)
      return construct(n, expected);
    return sequence(n, expected, true);
  case NodeKind::Unsafe: {
    ++unsafeDepth;
    v = sequence(n->children[0], expected, true);
    --unsafeDepth;
    return v;
  }
  case NodeKind::Move: {
    auto src = n->children[0];
    int i = src->kind == NodeKind::Name ? findLocal(src->text) : -1;
    if (i < 0 && consumedSelf >= 0) {
      bool implicit = src->kind == NodeKind::Name;
      bool explicitSelf = src->kind == NodeKind::Member && src->children.front()->kind == NodeKind::Name &&
                          src->children.front()->text == "self" && findLocal("self") == consumedSelf;
      if (implicit || explicitSelf) {
        auto field = std::ranges::find_if(owner->fields, [&](const Field &f) { return f.decl->name == src->text; });
        if (field != owner->fields.end()) {
          if (consumedFields.empty())
            fail(n->span, "cannot move a receiver field from a class that declares deinit", "E230");
          auto location = consumedField(*field, src->span);
          if (!p.validMoveParameter(location.type))
            fail(n->span, "move of a receiver field requires an owning, movable field", "E230");
          checkAccess(location, true, n->span);
          for (const auto &scope : scopes)
            for (int local : scope)
              if (initialized[local] && locals[local].deferredLoan &&
                  (bindingOrigin(local).protects(consumedSelf) || bindingOrigin(local).protects(location.local)))
                fail(n->span, "cannot move a receiver field used by a deferred cleanup", "E230");
          auto &state = consumedFields[field->index];
          v = {location.type, read(location, n->span, false)};
          if (location.type->kind == Kind::Box) v.movedBoxFrom = state.local;
          invalidateSubpositions(location, n->span);
          initialized[state.local] = false;
          if (state.alive) ir.CreateStore(ir.getFalse(), state.alive);
          break;
        }
      }
    }
    if (i < 0) fail(n->span, "move requires a complete local or parameter", "E230");
    auto l = name(src);
    v = takeOwnedLocal(i, l, n->span);
    break;
  }
  case NodeKind::Tuple:
  case NodeKind::Array: {
    bool array = n->kind == NodeKind::Array;
    Type *t = literal && literal->kind == Kind::Tuple && !array ? literal : nullptr;
    Type *element = nullptr;
    if (array) {
      element = parseType(n->type->children[1]);
      p.ensureSized(element, n->span);
      if (p.hasReference(element) && (!p.copyable(element) || p.drops(element)))
        fail(n->span, "arrays of references require copyable, non-owning elements", "E230");
      t = n->type->children[0] ? parseType(n->type) : p.aggregate(Kind::Array, {element}, n->children.size());
      if (t->count != n->children.size()) fail(n->span, "array initializer count does not match its length");
    }
    // Resolve the layout before emitting any element. A nested constructor
    // must see its final field address, including during partial unwinding.
    if (!t && localConstruction && localConstruction->initializer == n.get()) {
      auto *context = localConstruction->expected;
      if (context && context->kind == Kind::Tuple && !p.movable(context)) t = context;
      if (!t && !context) {
        // Literal defaults apply only without contextual types. Do not feed
        // them back into overload resolution as explicit argument types.
        auto layout = [&](auto &&self, const Ast &item) -> Type * {
          if (item->kind == NodeKind::Array) {
            if (item->type->children.front()) return parseType(item->type);
            auto *part = parseType(item->type->children[1]);
            p.ensureSized(part, item->span);
            return p.aggregate(Kind::Array, {part}, item->children.size());
          }
          if (item->kind != NodeKind::Tuple || item->type) {
            if (mathInteger(item)) return p.integer(32, true);
            return hint(item);
          }
          std::vector<Type *> parts;
          for (const auto &child : item->children) {
            auto *part = self(self, child);
            if (!part || part == p.neverTy || part == p.voidTy) return nullptr;
            p.ensureSized(part, child->span);
            parts.push_back(part);
          }
          return p.aggregate(Kind::Tuple, parts);
        };
        if (auto *inferred = layout(layout, n); inferred && !p.movable(inferred)) t = inferred;
      }
    }
    if (t && !array && t->parts.size() != n->children.size()) fail(n->span, "tuple arity mismatch");
    auto *destination = branchDestination(n, t);
    std::vector<Type *> types;
    std::vector<Value *> elements;
    std::vector<int> temporaries;
    bool temporaryBorrow = false;
    bool referenceElements = false;
    std::map<unsigned, Borrow> elementOrigins;
    std::vector<int> ownedAllocations;
    Borrow origin{};
    enter();
    for (unsigned i = 0; i < n->children.size(); ++i) {
      const auto &syntax = n->children[i];
      auto *expectedItem = array ? element : t ? t->parts[i] : nullptr;
      Value *address = nullptr;
      if (destination)
        address = array ? ir.CreateInBoundsGEP(t->ir, destination, {ir.getInt32(0), ir.getInt32(i)})
                        : ir.CreateStructGEP(t->ir, destination, i);
      LocalConstruction placement{syntax.get(), expectedItem, nullptr, address};
      llvm::SaveAndRestore target(localConstruction, address ? &placement : localConstruction);
      auto item = expectedItem && expectedItem->kind == Kind::Reference
                      ? borrowExpression(syntax, expectedItem)
                      : expression(syntax, expectedItem);
      if (!live()) {
        leave();
        return neverValue();
      }
      types.push_back(item.type);
      temporaryBorrow |= item.temporaryBorrow;
      rejectViewEscape(item, syntax->span);
      auto *value = placement.address ? nullptr : read(item, syntax->span);
      if (address && value) ir.CreateStore(value, address);
      if (!p.hasReference(item.type) && (carriesBorrow(item.type) || item.type->kind == Kind::Class)) {
        auto stored = storedBorrow(item);
        if (stored.raw || stored.elements) elementOrigins.emplace(i, std::move(stored));
      }
      if (p.hasReference(item.type)) {
        if (!p.copyable(item.type) || p.drops(item.type))
          fail(syntax->span, "aggregate reference elements must be read-only and copyable", "E230");
        referenceElements = true;
        if (item.origin.root >= 0) {
          holdBorrow(origin, item, value, syntax->span);
        } else if (item.hasBorrowPayload()) {
          fail(syntax->span, "aggregate reference element requires a tracked owner", "E230");
        }
      }
      int temporary = -1;
      if (p.drops(item.type)) {
        // Retain ownership until the remaining elements have been evaluated.
        temporary = bind("", item.type, true, address ? nullptr : value, n->span, {}, address);
        locals[temporary].name = " <element " + std::to_string(i) + ">";
        initialized[temporary].ownedAllocations = item.ownedAllocations;
        if (item.ownedAllocations)
          ownedAllocations.insert(ownedAllocations.end(), item.ownedAllocations->begin(), item.ownedAllocations->end());
      }
      elements.push_back(value);
      temporaries.push_back(temporary);
    }
    if (!t) t = p.aggregate(Kind::Tuple, types);
    if (referenceElements && (!p.copyable(t) || p.drops(t)))
      fail(n->span, "a tuple with references requires copyable, non-owning elements", "E230");
    Value *out = destination ? nullptr : Constant::getNullValue(t->ir);
    if (!destination && array) {
      // Building an LLVM constant one insertvalue at a time copies the
      // entire aggregate on each fold.
      std::vector<Constant *> initial;
      initial.reserve(elements.size());
      for (auto *item : elements) {
        auto *constant = dyn_cast<Constant>(item);
        initial.push_back(constant ? constant : PoisonValue::get(p.storage(element)));
      }
      out = ConstantArray::get(cast<ArrayType>(t->ir), initial);
    }
    for (unsigned i = 0; i < elements.size(); ++i) {
      if (!destination && (!array || !isa<Constant>(elements[i]))) out = ir.CreateInsertValue(out, elements[i], i);
      if (temporaries[i] != -1) setAlive(temporaries[i], false);
    }
    leave();
    if (!elementOrigins.empty())
      origin.elements = std::make_shared<const std::map<unsigned, Borrow>>(std::move(elementOrigins));
    v = {t, out, destination, false, -1, false, temporaryBorrow, origin, p.hasReference(t) && origin.root < 0};
    if (destination) {
      localConstruction->address = destination;
      v.constructedInPlace = true;
    }
    if (!ownedAllocations.empty())
      v.ownedAllocations = std::make_shared<const std::vector<int>>(std::move(ownedAllocations));
    break;
  }
  case NodeKind::Fields: {
    if (n->children.size() == n->names.size()) {
      if (!expected || expected->kind != Kind::Class)
        fail(n->span, "aggregate literal needs a concrete class target type", "E201");
      return construct(n, expected);
    }
    v = construct(n, explicitAggregateType(n));
    break;
  }
  case NodeKind::New:
    v = allocate(n);
    break;
  case NodeKind::Member:
    v = member(n);
    break;
  case NodeKind::Index:
  case NodeKind::Slice:
    v = index(n, literal);
    break;
  case NodeKind::Unary:
    v = unary(n, literal);
    break;
  case NodeKind::Binary:
    v = binary(n, literal);
    break;
  case NodeKind::Compare:
    v = chain(n);
    break;
  case NodeKind::If:
    v = conditional(n, expected);
    break;
  case NodeKind::Switch:
    v = match(n, expected);
    break;
  case NodeKind::Select:
    v = selection(n, expected);
    break;
  case NodeKind::Lambda:
    v = lambda(n, literal);
    break;
  case NodeKind::Call:
    v = call(n, expected);
    break;
  case NodeKind::For:
  case NodeKind::ForIn:
    v = loop(n);
    break;
  case NodeKind::Return: {
    if (deferredCleanup) fail(n->span, "deferred cleanup cannot return from the enclosing function", "E231");
    if (!result) fail(n->span, "return is unavailable in this constant initializer");
    if (generatorItem && !n->children.empty())
      fail(n->span, "generator return cannot have a value; use 'yield (a, b); return;' to yield a final tuple", "E231");
    auto out = n->children.empty() ? voidValue() : returnExpression(n->children[0]);
    if (live()) emitReturn(out, n->span);
    return neverValue();
  }
  case NodeKind::Break:
  case NodeKind::Continue: {
    if (loops.empty())
      fail(n->span, deferredCleanup ? "deferred cleanup cannot jump to an enclosing loop"
                                    : "loop control used outside a loop");
    auto target = std::ranges::find_if(loops.rbegin(), loops.rend(),
                                      [&](const Loop &loop) { return n->text.empty() || loop.label == n->text; });
    if (target == loops.rend()) fail(n->span, "unknown loop label '" + n->text + "'", "E110");
    auto &loop = *target;
    clean(loop.depth);
    if (n->kind == NodeKind::Break) {
      loop.breaks.push_back(initialized);
      ir.CreateBr(loop.leave);
    } else {
      loop.continues.push_back(initialized);
      ir.CreateBr(loop.next);
    }
    return neverValue();
  }
  default:
    fail(n->span, "unsupported expression", "E290");
  }
  v = coerce(v, expected, n->span);
  if (localConstruction && localConstruction->initializer == n.get() &&
      !localConstruction->acceptsErrorStatus && !localConstruction->preferExisting &&
      !localConstruction->address && (!localConstruction->expected || localConstruction->expected == v.type) &&
      v.borrowed && v.address && !p.movable(v.type) && p.copyable(v.type))
    return copyIntoPlacement(v, *localConstruction, n->span);
  return v;
}

} // namespace vqr::detail
