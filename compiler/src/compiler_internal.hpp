#pragma once

#include "codegen.hpp"
#include "inputs.hpp"

#include <llvm/BinaryFormat/Dwarf.h>
#include <llvm/Config/llvm-config.h>
#include <llvm/IR/DIBuilder.h>
#include <llvm/IR/Intrinsics.h>
#include <llvm/IR/Module.h>
#include <llvm/IR/Verifier.h>
#include <llvm/Support/raw_ostream.h>

#include <algorithm>
#include <array>
#include <charconv>
#include <deque>
#include <filesystem>
#include <functional>
#include <map>
#include <set>
#include <unordered_map>
#include <utility>

namespace vqr::detail {
using namespace llvm;

enum class Kind {
  Void,
  Never,
  Bool,
  Char,
  Int,
  Float,
  Text,
  View,
  Error,
  Optional,
  Result,
  Tuple,
  Array,
  Slice,
  Pointer,
  Reference,
  Box,
  Allocation,
  AllocationContext,
  RawStorage,
  Function,
  Closure,
  PatternRemainder,
  Generator,
  Class,
  Interface,
  Enum
};
struct Type;
struct FunctionEntry;
using Types = std::map<std::string, Type *>;
using Constants = std::map<std::string, std::pair<Type *, Constant *>>;

struct Definition {
  const File *file;
  const Decl *decl;
  Type *declaringType = nullptr;
  std::vector<unsigned> receiverPath{};
  bool publicPath = true;
};
enum class IndexAccess { None, Read, Write };
inline IndexAccess indexAccess(const Definition &def) {
  if (!def.file->standard || def.file->package != "core" || def.decl->kind != DeclKind::Interface)
    return IndexAccess::None;
  if (def.decl->name == "Indexable") return IndexAccess::Read;
  if (def.decl->name == "MutableIndexable") return IndexAccess::Write;
  return IndexAccess::None;
}
struct Variant {
  std::string name;
  APInt tag;
  std::vector<Type *> fields;
  unsigned offset;
};
struct Field {
  const Decl *decl;
  Type *type;
  unsigned index;
};

struct Capture {
  std::string name;
  Type *type;
  bool reference;
  bool writable;
  unsigned index;
  Span declaration{};
  Type *safeAlias = nullptr;
  bool scoped = false;
  ParameterMode callableContract = ParameterMode::Value;
  bool callableContractUnsafe = false;
};

struct CaptureAddress {
  unsigned index;
  std::vector<unsigned> fields;
  bool operator==(const CaptureAddress &) const = default;
};

inline Ast callableContractSyntax(const Decl &declaration, Ast type) {
  if (!type) return {};
  if (parameterMode(type) != ParameterMode::Value) type = type->children.front();
  if (type->kind != NodeKind::TypeName || !type->children.empty()) return {};
  auto generic = std::ranges::find(declaration.generics, type->text, &Parameter::name);
  if (generic != declaration.generics.end() && !generic->comptime)
    for (auto bound = generic->type; bound; bound = bound->tail)
      if (bound->kind == NodeKind::TypeFunction) return bound;
  return {};
}

struct Type {
  Kind kind;
  llvm::Type *ir;
  std::string name;
  std::vector<Type *> parts;
  unsigned bits = 0;
  bool sign = false;
  bool readOnly = false;
  std::uint64_t count = 0;
  Definition def{};
  std::vector<Field> fields;
  std::vector<Variant> variants;
  Constants comptimeArguments;
  std::vector<const Decl *> members;
  std::map<Type *, std::vector<Definition>> conformances;
  bool filling = false;
  bool filled = false;
  bool cAbi = false;
  bool unsafeCallable = false;
  bool scopedBorrow = false;
  std::vector<Capture> captures;
  std::optional<CaptureAddress> captureAddressResult;
  std::vector<Type *> callable;
  Function *callEntry = nullptr;
  ParameterMode callableReceiver = ParameterMode::In;
  std::vector<Ast> patterns;
  ParameterMode parameterMode = ParameterMode::Value;
  bool scopedCallableLoan = false;
  std::vector<unsigned> moveParameters;
  std::vector<unsigned> ownedParameters;
  FunctionEntry *generatorFactory = nullptr;
  Function *generatorResume = nullptr;
  std::array<Decl, 2> generatorMethods{};
};

inline bool numericCapability(std::string_view name) {
  return name == "Numeric" || name == "Integer" || name == "SignedInteger" ||
         name == "UnsignedInteger" || name == "Float";
}

inline ParameterMode callableParameterMode(const Type *type, unsigned index) {
  if (std::ranges::find(type->ownedParameters, index) != type->ownedParameters.end())
    return ParameterMode::Owned;
  if (std::ranges::find(type->moveParameters, index) != type->moveParameters.end())
    return ParameterMode::Move;
  const auto &parameters = type->kind == Kind::Closure ? type->callable : type->parts;
  return parameters[index]->parameterMode;
}

inline bool canWidenFunctionSafety(const Type *from, const Type *to) {
  return from && to && from->kind == Kind::Function && to->kind == Kind::Function &&
         !from->unsafeCallable && to->unsafeCallable && from->cAbi == to->cAbi && from->count == to->count &&
         from->parts == to->parts && from->moveParameters == to->moveParameters &&
         from->ownedParameters == to->ownedParameters;
}

// A scoped callable loan permits immediate invocation of the entire environment.
inline bool scopedCallableInput(const Type *type) {
  return type && type->scopedCallableLoan;
}

struct CapturedLoan {
  int root;
  int via;
  std::vector<unsigned> fields;
  bool exclusive;
  int subposition = -1;
  int captureIndex = -1;
  bool canProjectFields = true;

  bool operator==(const CapturedLoan &) const = default;
};

inline bool isStorageView(const Type *type) {
  return type->kind == Kind::Slice || type->kind == Kind::View;
}

inline const Type *addressWrapperPayload(const Type *type) {
  if (type->kind != Kind::Optional && type->kind != Kind::Result) return nullptr;
  do {
    type = type->parts.front();
  } while (type->kind == Kind::Optional || type->kind == Kind::Result);
  return type->kind == Kind::Pointer || isStorageView(type) ? type : nullptr;
}

inline bool isDirectOrWrappedStorageView(const Type *type) {
  const auto *payload = addressWrapperPayload(type);
  return isStorageView(type) || (payload && isStorageView(payload));
}

inline bool isFixedAddressAggregate(const Type *type) {
  return type->kind == Kind::Tuple || type->kind == Kind::Array;
}

struct RawAddressSource {
  int root;
  int subposition;
  int allocation;
  bool endedOnSelection = false;

  bool operator==(const RawAddressSource &) const = default;
};

struct Borrow {
  int root = -1;
  int via = -1;
  bool raw = false;
  // A read-only merge conservatively pins every possible source.
  std::shared_ptr<const std::vector<int>> alternatives{};
  std::vector<unsigned> fields{};
  bool checkedView = false;
  // Closure payloads preserve the authority, projection and mode of each
  // capture. The root/alternatives summary still serves escape checks.
  std::shared_ptr<const std::vector<CapturedLoan>> captures{};
  // Once a projection loses precision, fields describe the last known
  // storage enclosing the place. A later field access cannot refine it.
  bool canProjectFields = true;
  bool untrackedSliceElement = false;
  int subposition = -1;
  bool independentHeap = false;
  std::shared_ptr<const std::map<unsigned, Borrow>> elements{};
  // A value join can prove local storage without identifying one position.
  // This is an escape proof only; it does not pin any root or prove overlap.
  bool allRawOriginsLocal = false;
  int heapAllocation = -1;
  // Identity of a caller-supplied pointer value, distinct from its local slot.
  int addressValueParameter = -1;
  // A complete set of ordinary address candidates. Unlike checked
  // alternatives, these do not reserve locations or imply exclusivity.
  std::shared_ptr<const std::vector<RawAddressSource>> rawSources{};

  bool protects(int owner) const;
  bool overlaps(int owner, const Borrow &access) const;
  bool operator==(const Borrow &other) const;
};

// Identities of tracked Box allocations contained by a complete owning value.
// Shared only by compile-time flow snapshots, never by the running program.
using OwnedAllocations = std::shared_ptr<const std::vector<int>>;

struct ValueAt {
  Type *type = nullptr;
  Value *value = nullptr;
  Value *address = nullptr;
  bool writable = false;
  int local = -1;
  bool borrowed = false;
  bool temporaryBorrow = false;
  Borrow origin{};
  bool noPayload = false;
  int movedBoxFrom = -1;
  OwnedAllocations ownedAllocations{};
  int receiverPointerField = -1;
  bool constructedInPlace = false;
  bool indirectPlace = false;

  bool hasBorrowPayload() const {
    auto *constant = dyn_cast_or_null<Constant>(value);
    return !noPayload && (!constant || !constant->isNullValue());
  }

  bool hasViewPayload() const {
    if (type->kind != Kind::Result) return hasBorrowPayload();
    if (noPayload) return false;
    // A zero Result tag means success, including for an empty view.
    auto *constant = dyn_cast_or_null<Constant>(value);
    auto *tag = constant ? dyn_cast_or_null<ConstantInt>(constant->getAggregateElement(0u)) : nullptr;
    return !tag || tag->isZero();
  }
};

struct ReturnedFieldAddress {
  int parameter;
  std::vector<unsigned> projection;
  bool operator==(const ReturnedFieldAddress &) const = default;
};
using ReturnedFieldAddresses = std::map<unsigned, ReturnedFieldAddress>;

struct FunctionEntry {
  Definition def;
  Type *result;
  std::vector<Type *> parameters;
  Types substitutions;
  Constants constants;
  Function *ir;
  Type *owner = nullptr;
  bool lowering = false;
  bool lowered = false;
  Function *cBridge = nullptr;
  Type *generatorItem = nullptr;
  bool returnsInPlace = false;
  bool valueParametersInPlace = false;
  // Source slot and (for direct pointer results) proven field path.
  int returnedAddressParameter = -1;
  std::vector<unsigned> returnedAddressFields{};
  ReturnedFieldAddresses returnedFieldAddresses{};
  std::set<unsigned> entryReceiverPointerReads{};
};
struct GlobalEntry {
  Definition def;
  Type *type = nullptr;
  GlobalVariable *ir = nullptr;
  bool resolving = false;
};
struct Local {
  std::string name;
  Type *type;
  Value *slot;
  AllocaInst *order;
  Value *captureFlag;
  bool refCapture;
  std::size_t scope;
  bool writable;
  Constant *constant = nullptr;
  DILocalVariable *debug = nullptr;
  bool debugParameter = false;
  Type *reference = nullptr;
  Borrow origin{};
  Span declaration{};
  bool noBorrowPayload = false;
  std::optional<std::size_t> deferredCall = std::nullopt;
  int deferOuter = -1;
  bool receiverReservation = false;
  bool relocatedDeferLoan = false;
  bool staticGeneratorView = false;
  bool staticReadonlyView = false;
  Value *patternSubject = nullptr;
  bool borrowedParameter = false;
  int addressParameter = -1;
  int lambdaCapture = -1;
  bool deferredLoan = false;
  bool fixedAlias = false;
  int storageOwner = -1;
  std::vector<unsigned> storagePath{};
  ParameterMode callableContract = ParameterMode::Value;
  bool callableContractUnsafe = false;
  bool runtimeOnly = false;
  bool addressExposed = false;
  bool allocationIdentity = false;
};
struct BindingState {
  enum class Life { Uninitialized, MaybeInitialized, Alive, Ended, MaybeEnded, Invalidated, MaybeInvalidated };
  Life life = Life::Uninitialized;
  OwnedAllocations ownedAllocations{};
  std::shared_ptr<const Borrow> addressPayload;

  BindingState() = default;
  BindingState(bool alive) : life(alive ? Life::Alive : Life::Uninitialized) {}
  explicit operator bool() const { return life == Life::Alive; }
  bool uninitialized() const { return life == Life::Uninitialized; }
  bool ended() const { return life == Life::Ended; }
  bool mayHaveEnded() const { return ended() || life == Life::MaybeEnded; }
  bool mayHaveBeenInvalidated() const { return life == Life::Invalidated || life == Life::MaybeInvalidated; }
};
using BindingStates = std::vector<BindingState>;

struct Loop {
  BasicBlock *leave, *next;
  std::size_t depth;
  std::vector<BindingStates> continues, breaks;
  std::string label;
  std::map<int, Span> directInitializations;
};

class Program;
std::string bindingType(Type *type, const Source *source);

// During mutually recursive factory lowering, a temporary can refer to an
// identified frame type whose body is not yet finalized. Avoid asking LLVM's
// DataLayout to cache a layout for that opaque type.
class BodyBuilder : public IRBuilder<> {
  static MaybeAlign knownAlignment(llvm::Type *type) {
    return type->isSized() ? MaybeAlign() : MaybeAlign(1);
  }

public:
  using IRBuilder<>::IRBuilder;
  LoadInst *CreateLoad(llvm::Type *type, Value *ptr, const Twine &name = "") {
    return CreateLoad(type, ptr, false, name);
  }
  LoadInst *CreateLoad(llvm::Type *type, Value *ptr, const char *name) {
    return CreateLoad(type, ptr, false, name);
  }
  LoadInst *CreateLoad(llvm::Type *type, Value *ptr, bool isVolatile, const Twine &name = "") {
    return CreateAlignedLoad(type, ptr, knownAlignment(type), isVolatile, name);
  }
  StoreInst *CreateStore(Value *value, Value *ptr, bool isVolatile = false) {
    return CreateAlignedStore(value, ptr, knownAlignment(value->getType()), isVolatile);
  }
};

class Body {
public:
  Body(Program &program, const File &file, Function *function, Type *result, Types generics = {},
       bool constant = false, Type *owner = nullptr);
  void build(FunctionEntry &entry);
  void buildGenerator(FunctionEntry &entry);
  void verifyOwnedTransfer(int id, ValueAt source, Span span);
  ValueAt takeOwnedLocal(int id, ValueAt source, Span span);
  ValueAt expression(const Ast &node, Type *expected = nullptr);
  ValueAt coerce(ValueAt value, Type *expected, Span span);
  Value *read(ValueAt value, Span span, bool take = true);
  ValueAt place(const Ast &n);
  void emitReturn(ValueAt value, Span span);
  void setDebug(Span span);
  void bindConstant(const std::string &name, Type *type, Constant *constant, Span span);
  void importRuntimeNames(const Body &context);
  void debugLocal(int id, Span span, unsigned argument = 0);
  void debugValue(int id, bool alive);
  void emitDrop(Type *t, Value *address);
  void dropRemainder(Type *t, Value *address, const Ast &pattern);
  void emitCopy(Type *t, Value *source, Value *destination, Span span);
  BodyBuilder ir;

private:
  Program &p;
  const File &file;
  const File *defaultInitializerFile = nullptr;
  const File &lexicalFile() const { return defaultInitializerFile ? *defaultInitializerFile : file; }
  std::size_t firstVisibleScope = 0;
  const Constants *defaultInitializerConstants = nullptr;
  Function *fn;
  std::string functionName;
  Type *result;
  Types generics;
  bool evaluating = false;
  Type *owner;
  int consumedSelf = -1;
  struct ReceiverField {
    int local;
    AllocaInst *alive;
  };
  std::vector<ReceiverField> consumedFields;
  ValueAt consumedField(const Field &field, Span span);
  const ReceiverField *receiverField(int local) const;
  void requireCompleteReceiver(Span span);
  Type *closure = nullptr;
  bool sawCaptureReturn = false;
  bool sawPointerReturn = false;
  bool sawClassReturn = false;
  int returnedAddressParameter = -1;
  std::vector<unsigned> returnedAddressFields{};
  ReturnedFieldAddresses returnedFieldAddresses{};
  std::set<unsigned> entryReceiverPointerReads{};
  Type *generatorItem = nullptr;
  Span generatorSpan{};
  Value *generatorState = nullptr;
  SwitchInst *generatorDispatch = nullptr;
  std::vector<BasicBlock *> generatorContinuations;
  uint32_t generatorNextState = 4;
  void suspendGenerator(const Ast &node);
  void finishGenerator();
  void validateGeneratorLoans(Span span);
  bool generatorStaticView(ValueAt value, Span span);
  bool hasStaticReadonlyView(ValueAt value) const;
  static constexpr unsigned generatorCreated = 0, generatorRunning = 1,
                            generatorClosing = 2, generatorCompleted = 3;
  unsigned unsafeDepth = 0;
  unsigned explicitBorrowDepth = 0;
  bool bindingAlias = false;
  struct LocalConstruction {
    const Node *initializer;
    Type *expected;
    Value *address = nullptr;
    Value *destination = nullptr;
    bool acceptsErrorStatus = false;
    Value *errorStatus = nullptr;
    bool preferExisting = false;
  };
  LocalConstruction *localConstruction = nullptr;
  Value *returnDestination = nullptr;
  bool constructingReturn = false;
  Value *callResultSlot(const Ast &call, Type *object, bool fallible);
  ValueAt finishPlacedCall(Type *object, Value *address, Value *status,
                           bool temporaryBorrow = false, Borrow origin = {});
  ValueAt returnExpression(const Ast &n);
  SmallVector<int, 4> initializingBindings;
  std::optional<std::size_t> repeatedHeaderScope;
  bool positionContext = false;
  // Only the base chain of a requested place inherits its access mode.
  // An index expression and other nested operands remain ordinary reads.
  const Node *writablePath = nullptr;
  bool requestsWritableIndex(const Ast &index) const;
  bool ordinaryBorrowPosition = false;
  struct DeferredCall {
    FunctionType *signature;
    AttributeList attributes;
    CallingConv::ID convention;
    Span span;
    Value *callee;
    struct Argument {
      llvm::Type *type;
      AllocaInst *slot;
      bool frameRelative;
    };
    std::vector<Argument> arguments;
    bool requiresFixedFrame = false;
  };
  struct DeferRegistration {
    std::size_t scope;
    bool completed = false;
    bool requiresFixedFrame = false;
  };
  std::vector<Local> locals;
  std::vector<int> exposedBorrowContents;
  std::vector<DeferredCall> deferredCalls;
  bool deferredCleanup = false;
  bool registeringDefer = false;
  std::map<int, bool> deferredCaptureWrites;
  std::map<const Node *, Type *> plannedClosures;
  std::multiset<int> patternBorrows;
  std::vector<std::vector<int>> scopes;
  const Decl *activePack = nullptr;
  struct PackAlias { std::size_t scope; std::string name; int local; };
  std::vector<PackAlias> packAliases;
  const std::vector<std::string> *packElements(std::string_view name) const;
  Ast expandPackArguments(const Ast &call);
  ValueAt packLoop(const Ast &loop, const std::vector<std::string> &elements);
  std::size_t temporaryScope = 0;
  BindingStates initialized;
  std::vector<Loop> loops;
  struct PropagationHandler {
    bool catchesErrors;
    std::size_t depth;
    BasicBlock *target;
    PHINode *error;
    std::vector<BindingStates> states;
  };
  std::vector<PropagationHandler *> propagationHandlers;
  bool constructing = false;
  int returnRoot = -1;
  bool checkedViewReturn = false;
  std::set<unsigned> constructed;
  DISubprogram *debug = nullptr;

  bool live() const { return !ir.GetInsertBlock()->getTerminator(); }
  BasicBlock *block(std::string_view name);
  AllocaInst *rawSlot(llvm::Type *t, std::string_view name);
  AllocaInst *slot(Type *t, std::string_view name);
  AllocaInst *cleanupOrder();
  int bind(std::string name, Type *t, bool writable, Value *initial, Span span,
           std::optional<std::size_t> scope = {}, Value *constructedAddress = nullptr);
  bool carriesBorrow(Type *t);
  void rejectTemporaryBorrow(ValueAt value, Span span);
  void indexSymbol(Span occurrence, Span declaration, bool definition = false);
  void indexField(Span occurrence, Type *type, const Decl &field);
  void indexLocal(int id, Span declaration);
  void hintBinding(Span span, Type *type, EditorHints::BindingKind kind = EditorHints::BindingKind::Local);
  int findLocal(std::string_view name) const;
  void enter() { scopes.emplace_back(); }
  void leave();
  void clean(std::size_t depth);
  void drop(Type *t, Value *address);
  void dropLocal(int index);
  void emitCleanup(int index);
  void registerDefer(CallInst *call, Span span, DeferRegistration &registration);
  void registerDeferBlock(const Ast &block, Span span, DeferRegistration &registration);
  void holdDeferCapture(int local, bool write, Span span, std::size_t scope);
  void validateDeferredBorrow(ValueAt value, Span span, std::size_t scope, bool closureEnvironment = false);
  int reserveDeferredArgument(ValueAt value, Span span, std::size_t scope);
  void retainDeferredLocal(int index, std::size_t scope);
  void requireInit(ValueAt v, Span span);
  bool requireLiveRoot(int root, bool raw, Span span);
  void recheckCallBorrow(const Borrow &origin, Span span, ArrayRef<int> transferredBoxes = {});
  void checkAccess(ValueAt v, bool write, Span span);
  void noteReceiverPointerRead(ValueAt value, bool invokesReceiver = false);
  bool hasReceiverReservation(const ValueAt &v) const;
  void checkRootAccess(int root, Borrow origin, bool write, Span span, int carrier = -1);
  Borrow joinBorrow(Borrow left, Borrow right, Type *type, Span span);
  void invalidateOwnedAddresses(ValueAt owner);
  void trackSubposition(Borrow &origin);
  void requireSubposition(const Borrow &origin, Span span);
  void invalidateSubpositions(ValueAt destination, Span span);
  ValueAt dereference(ValueAt v, Span span, bool implicit = false);
  void checkUnwrap(Value *present, Span span, Value *error = nullptr, Value *message = nullptr);
  Value *checkedNumber(std::string_view op, Value *a, Value *b, bool sign, bool rightSign);
  ValueAt borrow(ValueAt v, Type *t, Span span, bool materialize);
  ValueAt borrowExpression(const Ast &n, Type *t);
  void validateScopedCallArgument(const Ast &arg, Type *parameter);
  ValueAt argument(const Ast &n, Type *t, ParameterMode passing = ParameterMode::Value,
                   ValueAt *comparisonMiddle = nullptr);
  ValueAt copyIntoPlacement(ValueAt value, LocalConstruction &placement, Span span);
  ValueAt placedValueArgument(const Ast &syntax, Type *t, DeferRegistration *defer,
                              ValueAt *comparisonMiddle = nullptr);
  ValueAt referenceName(int local, Span span);
  Type *referenceHint(const Ast &n);
  bool tracksAddressPayload(int id) const;
  const Borrow &bindingOrigin(int id) const;
  void setBindingOrigin(int id, Borrow origin);
  Borrow storedBorrow(const ValueAt &value) const;
  void exposeBorrowContents(int owner);
  void endOwnedAllocations(int owner);
  bool stillOwnsAllocation(int owner, int allocation) const;
  bool hasLiveAllocationOwner(int allocation) const;
  void forgetExposedBorrowContents();
  void recordBorrow(int local, ValueAt v, Span span);
  void holdBorrow(Borrow &combined, ValueAt value, Value *stored, Span span);
  void holdCaptureBorrow(std::vector<CapturedLoan> &loans, ValueAt value, int captureIndex, Span span);
  Borrow captureBorrow(std::vector<CapturedLoan> loans, int carrier = -1);
  bool rawSourceEnded(const RawAddressSource &source, llvm::ArrayRef<BindingState> states) const;
  void mergeValueBorrow(Borrow &combined, bool &payload, ValueAt value, Span span,
                        const BindingStates *incoming = nullptr);
  void setAlive(int local, bool alive);
  void registerDrop(int local, bool alive);
  void merge(const std::vector<BindingStates> &edges, std::size_t size);
  void statement(const Ast &n);
  void statementContents(const Ast &n, std::size_t bindingScope);
  Value *branchDestination(const Ast &n, Type *type);
  ValueAt branchValue(const Ast &n, Type *type, Value *destination);
  void mergeConstructedBranch(ValueAt &merged, ValueAt value, Value *destination, Span span);
  ValueAt sequence(const Ast &n, Type *expected, bool scoped, bool functionBody = false,
                   Value *finalAddress = nullptr);
  ValueAt name(const Ast &n, bool useScopedCallable = false);
  ValueAt numeric(const Ast &n, Type *expected);
  ValueAt dotReceiver(ValueAt value, std::string_view member, Span span, bool pointerOffset = false);
  ValueAt member(const Ast &n);
  ValueAt index(const Ast &n, Type *expected);
  Value *arrayStorage(ValueAt array, Span span, std::size_t scope);
  int borrowSlot(Type *type, std::size_t scope);
  int pinBorrow(ValueAt value, Span span, std::size_t scope);
  ValueAt unary(const Ast &n, Type *expected);
  ValueAt binary(const Ast &n, Type *expected);
  ValueAt keepOperatorOperand(ValueAt value, Span span);
  ValueAt overloadOperator(std::string_view op, ValueAt left, const Ast &right, Span span,
                           ValueAt *comparisonMiddle = nullptr);
  ValueAt compareText(const Ast &node, ValueAt left);
  ValueAt operate(std::string_view op, ValueAt left, ValueAt right, Span span);
  ValueAt chain(const Ast &n);
  ValueAt conditional(const Ast &n, Type *expected);
  void propagateTo(PropagationHandler &handler, Value *error);
  ValueAt fallback(const Ast &n, Type *expected);
  ValueAt loop(const Ast &n);
  ValueAt call(const Ast &n, Type *expected, DeferRegistration *defer = nullptr);
  ValueAt atomicIntrinsic(std::string_view op, const Ast &n, const std::vector<Ast> &types);
  ValueAt bitIntrinsic(std::string_view op, const Ast &n, const std::vector<Ast> &types);
  ValueAt threadIntrinsic(std::string_view op, const Ast &n, const std::vector<Ast> &types);
  ValueAt taskIntrinsic(std::string_view op, const Ast &n, const std::vector<Ast> &types);
  ValueAt syncIntrinsic(std::string_view op, const Ast &n);
  ValueAt sourceLocation(Type *type, Span span);
  ValueAt standardIntrinsic(std::string_view key, const Ast &n, const std::vector<Ast> &types);
  ValueAt builtin(std::string_view key, const Ast &n, const std::vector<Ast> &types, Type *expected);
  bool inferCallArguments(const Ast &n, Definition def, const std::set<std::string> &typeNames,
                          const std::set<std::string> &valueNames, Types &subst, Constants &inferredValues,
                          std::optional<std::size_t> *packArity = nullptr);
  Type *constructorHint(const Ast &n, Type *object);
  Type *inferClassConstruction(const Ast &n, Definition definition, Type *expected, bool required);
  ValueAt invoke(const Ast &n, const std::vector<Definition> &defs, const std::vector<Ast> &typeArgs,
                 std::optional<ValueAt> receiver = std::nullopt, Type *classType = nullptr,
                 bool delegation = false, DeferRegistration *defer = nullptr, bool typeOnly = false,
                 ValueAt *comparisonMiddle = nullptr);
  ValueAt construct(const Ast &n, Type *t, const std::vector<Definition> &defs = {});
  ValueAt allocate(const Ast &n);
  ValueAt lambda(const Ast &n, Type *expected, bool planOnly = false);
  ValueAt materializeClosure(const Ast &n, Type *type);
  void bindCapture(const Capture &capture, Value *environment, Span span);
  Value *allocateAligned(Value *alignment, Value *bytes);
  void freeAllocation(Value *address, bool aligned);
  void releaseBox(Value *address, Value *context);
  Value *textView(ValueAt value, Span span);
  Borrow textViewOrigin(ValueAt source);
  Borrow viewOrigin(ValueAt source, bool ownsStorage, bool force = false) const;
  ValueAt trackView(ValueAt value, Span span);
  void rejectViewEscape(ValueAt value, Span span);
  void disposeTemporary(ValueAt value, Span span);
  ValueAt match(const Ast &n, Type *expected);
  ValueAt selection(const Ast &n, Type *expected);
  void checkPattern(const Ast &pattern, ValueAt subject, BasicBlock *failure,
                    std::vector<std::pair<Ast, ValueAt>> &bindings);
  void assertCondition(Value *test, BasicBlock *failure);
  ValueAt castNumber(Type *to, const Ast &arg, Span span);
  Type *parseType(const Ast &n);
  Constants visibleConstants() const;
  Type *explicitAggregateType(const Ast &n);
  Type *hint(const Ast &n);
  Type *branchHint(const Ast &n);
  ValueAt wrap(Type *t, Value *payload, bool present);
  ValueAt payload(ValueAt source, unsigned index, Type *type);
  ValueAt asPointer(ValueAt v, Span span);
  ValueAt voidValue();
  ValueAt neverValue();
};

class Program {
public:
  Program(LLVMContext &context, TargetMachine &target, const Options &options, Inputs &inputs);
  std::unique_ptr<Module> build();
  LLVMContext &context;
  std::unique_ptr<Module> module;
  const Options &options;
  Inputs &inputs;
  const std::deque<File> &files;
  std::size_t indexed = 0;
  void indexFiles();
  std::string root;
  std::deque<Type> types;
  Types canonical;
  std::map<std::string, std::vector<Definition>> definitions;
  std::map<std::string, GlobalEntry> globals;
  std::map<std::string, FunctionEntry> functions;
  std::map<std::pair<const Decl *, std::size_t>, Decl> packInstances;
  Definition specializePacks(Definition definition, std::size_t argumentCount,
                              std::size_t standaloneTypeCount = 0);
  std::vector<AllocaInst *> deferredStackAlignment;
  std::set<std::string> cSymbols;
  unsigned lambdaCount = 0, matchCount = 0;
  std::map<std::string, Constant *> strings;
  std::map<Type *, Function *> dropFunctions, copyFunctions;
  struct GenericInterfaceLookup {
    Type *interface;
    const Decl *method;
    Types types;
    Constants values;
    Function *function;
    std::map<GlobalVariable *, Function *> targets;
  };
  std::deque<GenericInterfaceLookup> genericInterfaceLookups;
  std::map<std::pair<Type *, Type *>, GlobalVariable *> interfaceTables;
  std::map<std::pair<Type *, Type *>, Function *> allocatorReleaseFunctions;
  Type *allocationContext = nullptr;
  std::set<const Decl *> aliases;
  unsigned layoutDepth = 0;
  bool checkingLayoutConstraints = false;
  std::vector<Type *> layoutConstraints;
  Type *voidTy, *neverTy, *boolTy, *charTy, *errorTy, *sizeTy, *textTy, *viewTy;
  std::unique_ptr<DIBuilder> debug;
  std::map<Type *, DIType *> debugTypes;
  DIType *debugType(Type *type);
  DICompileUnit *unit = nullptr;

  Type *add(Kind kind, llvm::Type *ir, std::string name, std::vector<Type *> parts = {});
  Type *integer(unsigned bits, bool sign);
  std::size_t functionBorrow(llvm::ArrayRef<Type *> parameters, Type *result, std::size_t explicitSource,
                             Span span);
  Type *aggregate(Kind kind, std::vector<Type *> parts, std::uint64_t count = 0, bool cAbi = false,
                  std::vector<unsigned> moveParameters = {}, bool unsafeCallable = false,
                  std::vector<unsigned> ownedParameters = {});
  Type *pointer(Type *t, bool readOnly);
  Type *reference(Type *t, bool readOnly, ParameterMode mode = ParameterMode::Value);
  bool hasReference(Type *t);
  bool generatorBorrowed(Type *t, Span span, bool includeViews = true);
  bool readonlyView(Type *t) const;
  bool wrappedReadonlyView(Type *t) const;
  bool checkedViewResult(Type *t) const;
  bool scopedViewInput(Type *t) const;
  bool canAdaptViewInput(Type *from, Type *target) const;
  static bool canNarrowAddressPermission(Type *from, Type *target);
  static bool interfacePointerShape(Type *from, Type *target);
  bool canAdaptInterfacePointer(Type *from, Type *target, Span use);
  bool viewContractSource(Type *parameter) const;
  int borrowParameter(Definition def, const std::vector<Type *> &parameters, Type *result, bool receiver);
  Type *slice(Type *t, bool readOnly);
  Type *box(Type *t);
  std::pair<Type *, Constant *> boxLayout(Type *element, Type *allocator);
  Function *boxRelease(Type *element, Type *allocator);
  Type *rawStorage(Type *element, Span span);
  bool isCoreTuple(const File &file, std::string_view name) const;
  Type *type(const Ast &n, const File &file, const Types &generics = {}, const Constants &values = {});
  Type *named(std::string name, const File &file, Span span, const Types &generics = {},
              const std::vector<Ast> &args = {}, const Constants &values = {}, Span occurrence = {});
  Type *nominal(Definition def, const std::vector<Type *> &args, bool complete = true,
                const Constants &values = {});
  std::pair<Type *, Constant *> genericValue(const Ast &arg, const File &file, Type *expected,
                                             const Types &types, const Constants &values);
  void fill(Type *t, const Types &substitutions);
  void validateConsumingOverloads(Type *type);
  void validatePromotions(Type *type);
  std::vector<const Decl *> resolvedMembers(Type *t, std::string_view name = {},
                                            std::optional<bool> associated = {});
  void validateInterfaces(Type *type);
  bool matchesGenericInterface(Definition required, const Types &requiredTypes,
                               const Constants &requiredValues, Definition method,
                               const Types &methodTypes, const Constants &methodValues);
  Function *genericInterfaceLookup(Type *interface, const Decl &method, const Types &types,
                                   const Constants &values);
  Function *interfaceThunk(Type *type, const Definition &method, FunctionEntry &entry);
  void prepareGenericInterfaces();
  void emitGenericInterfaces();
  GlobalVariable *interfaceTable(Type *type, Type *interface, Span span);
  void ensureSized(Type *t, Span span);
  bool copyable(Type *t);
  bool displayable(Type *t) const;
  void verifyValueParameter(Type *t, ParameterMode mode, Span span);
  bool satisfies(Type *t, const Ast &constraint, const File &file, const Types &generics = {},
                 const Constants &values = {});
  bool movable(Type *t);
  bool validMoveParameter(Type *t);
  bool transferable(Type *t, bool shared);
  bool drops(Type *t);
  bool customCopy(Type *t);
  Function *dropGlue(Type *t);
  void buildDropGlue(Type *t, Function *function);
  Function *copyGlue(Type *t, Span span);
  std::string attribute(const Decl &d, std::string_view key);
  std::vector<Definition> resolve(const File &f, std::string_view name, Span span);
  std::vector<Definition> methods(Type *t, std::string_view name, bool isStatic, bool keepHidden = false);
  std::string import(const File &f, std::string_view name);
  std::pair<Type *, Constant *> globalInitializer(Definition def, Type *expected);
  GlobalEntry &global(Definition d);
  std::vector<Type *> parameters(Definition def, const Types &types, Type *owner,
                                 const Constants &values = {},
                                 std::optional<unsigned> *invalidMove = nullptr);
  FunctionEntry &function(Definition d, Types substitutions = {}, Type *owner = nullptr,
                          Constants values = {});
  void lower(FunctionEntry &entry, bool needBody = false);
  Type *inPlaceReturnObject(Type *result);
  bool inPlaceValueParameter(Type *t);
  FunctionType *loweredFunctionType(Type *result, std::vector<llvm::Type *> parameters, bool inPlace);
  Type *signature(FunctionEntry &entry);
  std::pair<Type *, Constant *> evaluate(const Ast &node, const File &file, Type *expected,
                                         const Types &generics, const Constants &values = {},
                                         const Body *lexicalContext = nullptr);
  Constant *bytes(const std::string &text);
  Value *standardStream(IRBuilder<> &builder, bool error);
  std::uint32_t errorCode(Definition def, std::string_view member);
  llvm::Type *storage(Type *t) { return t->ir->isVoidTy() ? StructType::get(context) : t->ir; }
  Triple targetTriple() const { return Triple(module->getTargetTriple()); }
  bool hasCLayout(Type *type, Span span);
  bool hasAggregateCAbi(Type *result, ArrayRef<Type *> params);
  void validateCAbi(Type *result, ArrayRef<Type *> params, Span span);
  Function *bridgeC(Function *body, Type *result, ArrayRef<Type *> params, Definition definition);
  Value *callIndirectC(IRBuilder<> &builder, Value *target, Type *result, ArrayRef<Type *> params,
                       ArrayRef<Value *> args, Span span);
  bool scalarCAbi() const;
  bool extendCNarrowInteger() const;
  bool hostedLinux64() const {
    auto target = targetTriple();
    return options.profile == "hosted" && target.isOSLinux() && target.isGNUEnvironment() &&
           (target.getArch() == Triple::x86_64 || target.getArch() == Triple::aarch64) && pointerBits() == 64;
  }
  bool hostedMac64() const {
    auto target = targetTriple();
    return options.profile == "hosted" && target.isMacOSX() &&
           (target.getArch() == llvm::Triple::x86_64 || target.getArch() == llvm::Triple::aarch64);
  }
  bool hostedWindows64() const {
    auto target = targetTriple();
    return options.profile == "hosted" && target.isWindowsMSVCEnvironment() &&
           (target.getArch() == Triple::x86_64 || target.getArch() == Triple::aarch64);
  }
  bool heapAvailable() const {
    return options.profile == "hosted" && (targetTriple().isOSLinux() || hostedMac64() || hostedWindows64());
  }
  unsigned pointerBits() const { return module->getDataLayout().getPointerSizeInBits(); }
  std::string key(Definition d) const {
    return d.file->module +
           (d.decl->name == "main" && !d.decl->external && !d.decl->exported ? ":" + d.file->identity : "") +
           "." + d.decl->name;
  }
  Types classTypes(Type *t) {
    Types out{{"Self", t}};
    if (t->kind == Kind::Generator) return out;
    std::size_t i = 0;
    for (const auto &g : t->def.decl->generics)
      if (!g.comptime) out[g.name] = t->parts[i++];
    return out;
  }
private:
  std::deque<std::pair<Type *, Span>> pendingValueParameters;
  std::vector<FunctionEntry *> activeGeneratorLayouts;
  std::deque<FunctionEntry *> pendingGeneratorCallees;
  bool drainingGeneratorCallees = false;
};

std::string path(const Ast &node);
std::string typeKey(std::string key, const std::vector<Type *> &parts);
bool hasComptimeParameters(const Decl &declaration);

} // namespace vqr::detail
