"""English repair contracts shared by the semantic history builder and selector.

These are deliberately independent of case IDs, scores and upstream commits.
Each key denotes one prerequisite that a target source checker can establish.
Operations can complement one another only on independent target witnesses.
All relations below are scoped to the same resource or operation, never just
to files in a common directory.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Role:
    condition: str
    action: str
    exception: str
    postcheck: str


ROLES = {
    # Acquisition, rollback and destruction
    "acquire_failure": Role(
        "A failed constructor has already stored a handle in an externally inspected slot.",
        "Reset the failed acquisition to the documented empty state before exposing the error.",
        "Keep valid handles owned by a previous successful initialization.",
        "Check the slot read by cleanup and by the next attempt."),
    "acquired_stage": Role(
        "A failure occurs after some setup stages completed and before ownership was transferred.",
        "Unwind completed stages in reverse order, starting with the last successful acquisition.",
        "Skip stages owned by the failing helper or an enclosing common destructor.",
        "Match each success point to one release path at every later failure."),
    "partial_init": Role(
        "A compound initializer can fail at stages with different cleanup obligations.",
        "Separate the return checks so each failure reaches its own unwind entry and preserves the original error.",
        "Keep combined initialization where the callee already guarantees atomic rollback.",
        "Inspect failure before the first success, partial success and full initialization."),
    "error_exit": Role(
        "A failure branch bypasses an existing cleanup path or continues after a failed prerequisite.",
        "Direct the failing branch to the cleanup level that owns its resources and propagate the original failure.",
        "An optional miss or successful transfer may legitimately continue.",
        "Check branch boundaries, final status and all exits from the failure block."),
    "release_owner": Role(
        "A live object reaches a terminal exit while this path still owns it.",
        "Reclaim the owned resource at the final exit and invalidate any reachable ownership slot.",
        "Do not release a borrowed object or an object handed to a callback.",
        "Verify that all final paths release exactly once and later readers see no stale owner."),
    "double_release": Role(
        "A centralized finalizer already disposes of the resource another path attempts to destroy.",
        "Give one path sole responsibility for destruction, retaining any separate reference drops.",
        "Two independent acquisitions may require two releases.",
        "Follow both paths through rollback and normal close and count transfers separately."),
    "dev_lifetime": Role(
        "A published device can remain referenced after deregistration.",
        "Move destruction of the backing object to the final device release and wire it before registration.",
        "An unpublished allocation that never reached device initialization can have ordinary local cleanup.",
        "Trace last-close and registration-failure ownership through the release callback."),
    "minor_lifetime": Role(
        "A numbered device may still be reachable by old open handles after unregistration.",
        "Keep the identifier reserved until the last reference to its device goes away.",
        "An identifier acquired before device initialization needs its own early rollback.",
        "Check for premature identifier reuse and one final return to the allocator."),
    "registration_rollback": Role(
        "Registration can fail after device initialization has transferred lifetime control.",
        "Undo publication in reverse order, then drop the initialized reference with the device API.",
        "Do not unregister an object whose registration never succeeded.",
        "Compare each publication success edge with the teardown API on every subsequent error."),
    "teardown_order": Role(
        "A dependent cleanup operation can still use parent storage or a shared service.",
        "Stop new users, release dependents while their providers are live, then destroy the providers.",
        "A retained reference can extend the dependency beyond an earlier detach operation.",
        "Follow callbacks triggered by each release, including partial construction failures."),
    "lookup_exit": Role(
        "A successful lookup transfers a reference before dispatch can fail or reject the request.",
        "Identify the reference returned by each parallel lookup and balance it on every rejected path.",
        "A failed lookup, borrowed result or successful transfer carries no local drop.",
        "Compare success and rejection paths for every caller and check the conditional braces."),
    "list_reference": Role(
        "A callback inside a list walk can unlink the current element or a saved successor.",
        "Re-read the protected head after destructive callbacks or pin the successor under its owner lock.",
        "Do not retain raw next pointers across a callback that can delete the successor.",
        "Check progress and the lifetime of each cursor after the callback returns."),
    "file_ownership": Role(
        "A request retains a file slot after its file has ceased to be owned.",
        "Return the acquired file reference at its final use and invalidate the stale request slot.",
        "Fixed-file and borrowed-file paths can follow different release protocols.",
        "Check the slot sentinel observed by polling, cancellation and completion."),
    "ref_balance": Role(
        "An operation temporarily loses the lock that keeps its object alive.",
        "Take a temporary reference before unlocking, reacquire the lock, revalidate state and balance the reference.",
        "An independent caller reference may already cover the whole unlocked interval.",
        "Count holds and puts across both failed and successful lock reacquisition."),
    "queue_cleanup": Role(
        "A closing endpoint owns queued packets after it stops accepting new submissions.",
        "Detach the endpoint from producers and drain its pending queue under the queue's shutdown discipline.",
        "A shared queue may still contain packets belonging to other live endpoints.",
        "Check teardown ordering against enqueue and the destructor of each detached item."),

    # Work, lock ordering and publication
    "worker_owner": Role(
        "The worker holds a temporary reference to an object whose dependent is still needed by its owner.",
        "Leave the dependency attached through worker completion and let the final owner release it after the last user.",
        "Keep the worker's own reference drop and any resources it owns exclusively.",
        "Compare all worker exits with other consumers and the final owner destructor."),
    "worker_wait": Role(
        "An owner can return or destroy state before asynchronous activity has completed.",
        "Identify the exact completion that makes dependent storage safe and wait without holding a lock needed by the producer.",
        "Skip an additional wait where the existing lifecycle already joins the producer.",
        "Verify wakeup progress on both success and cancellation and check nested locks."),
    "async_cleanup": Role(
        "Teardown can block indefinitely awaiting an external producer while a reader is asleep.",
        "Notify the blocked reader of cancellation without requiring new data, retaining ownership of queued buffers.",
        "The completion must not advertise successful data delivery or end a live DMA transfer.",
        "Check cleanup progress with no producer activity and verify reader behavior on an empty wakeup."),
    "async_reader_exit": Role(
        "A cleanup notification shares the data completion channel and can arrive without payload.",
        "Distinguish a cancellation wakeup from data delivery and return the partial count without consuming a queued buffer.",
        "Ordinary producer completions must keep their copy and requeue semantics.",
        "Inspect the wakeup with zero bytes and with previously copied bytes."),
    "async_buffer": Role(
        "A submitted asynchronous transfer can outlive local setup storage.",
        "Store matching allocation and DMA handles in the transfer owner and release them after the last completion.",
        "Do not separately free storage already owned by the transfer framework.",
        "Pair the allocator, device, address, size and handle on error and normal teardown."),
    "cancel_sync": Role(
        "An initialized work item may be pending or running while its owner stops.",
        "Cancel that specific item synchronously before freeing its owner and gate any producer that can resubmit it.",
        "Never wait from the same work item or while holding a lock required by its callback.",
        "Check partial setup, queued work, running work and requeue after shutdown."),
    "flush_order": Role(
        "A live producer can enter a critical path while a shared mode changes.",
        "Pause the producer, drain in-flight users, change the mode, then restore admission on the proper exits.",
        "Independent users must retain their existing stop reasons.",
        "Check barriers before the state change and wakeups after successful or failed transition."),
    "waiter_state": Role(
        "A sleep or poll request can coexist with a second operation on the same queue.",
        "Track the affected wait entry or sleeping interval under the queue lock and clear it on each wakeup or abort.",
        "Do not collapse distinct wait entries into one unrelated flag.",
        "Check setup, interrupted sleep, wakeup and repeated operations on shared descriptors."),
    "queue_admission": Role(
        "Queue operations can invalidate a buffer while a recorded dequeue waiter is asleep.",
        "Test the queue's active waiter state before accepting incompatible creation or allocation requests.",
        "Preserve permitted zero-count release operations and compatible requests.",
        "Compare allocation, creation and ordinary dequeue admission on duplicate descriptors."),
    "lock_context": Role(
        "A protected access or its cleanup straddles an explicit lock ownership boundary.",
        "Keep shared observations under the right lock and report any transfer of lock ownership to the caller.",
        "Move operations that may sleep outside non-sleepable critical sections without losing object lifetime.",
        "Verify lock state on entry, failure, handoff and final return."),
    "lock_order": Role(
        "Two callers can acquire related locks in opposite order or wait while holding another instance.",
        "Break the dependency at the blocking edge and preserve object lifetime across any unlocked interval.",
        "A nested lock annotation is justified only by an actual strict hierarchy.",
        "Inspect the inverse call path and any callback that can reacquire the outer lock."),
    "irq_wait": Role(
        "A manually managed wait queue participates in a dependency shared with interrupt context.",
        "Apply the required interrupt masking around queue operations including the release and reacquisition around sleep.",
        "Preserve the caller's prior interrupt state where entry state varies.",
        "Match every masked acquisition with restoration and verify scheduling occurs unlocked."),
    "irq_peers": Role(
        "Independent lock sites share a dependency with interrupt or bottom-half handlers.",
        "Use the same required interrupt discipline at every independent acquisition and corresponding exit.",
        "Do not enable interrupts under an outer mask or substitute bottom-half masking for hard IRQ exclusion.",
        "Inspect early exits, paired sites and nested callers for matching restoration."),
    "rcu_walk": Role(
        "A lockless reader can observe entries removed concurrently from a shared structure.",
        "Protect the full lookup and traversal with the required RCU protocol, preserving any retry or fallback.",
        "An RCU read lock does not serialize writers or permit blocking operations.",
        "Trace cursor lifetime from first lookup through every return and nested loop."),
    "rcu_effect": Role(
        "An RCU traversal or deferred callback invokes work that requires process context.",
        "Separate read-side traversal from blocking work and transfer a stable reference to the appropriate context.",
        "Never move an unpinned object reference beyond its protection interval.",
        "Confirm the grace period, queue ownership, process context and final object release."),
    "freeze_caller": Role(
        "A synchronous filesystem operation already excludes freeze before invoking a shared writer.",
        "Isolate the inner write under the verified caller precondition to avoid taking freeze protection again.",
        "A background caller may lack that precondition.",
        "Trace each synchronous caller's protection and its lifetime through the write."),
    "freeze_worker": Role(
        "A background writer invokes a helper without the foreground caller's freeze exclusion.",
        "Wrap the worker's write in matching freeze protection and preserve the worker's progress requirements.",
        "A nonblocking trylock can skip a write only when the worker permits deferral.",
        "Verify begin and end protection at every worker call including errors."),
    "exclusive_claim": Role(
        "Cache invalidation can run under a different exclusive owner of the device.",
        "Establish exclusive access before invalidating the range and release only a claim obtained for this operation.",
        "An already exclusive file must not reacquire its own claim.",
        "Inspect conflict rejection, temporary claim release and preservation of the caller's existing access."),
    "net_exit": Role(
        "A namespace starts removal while notifications or pending transactions can still reference it.",
        "Separate new-event admission from teardown cleanup and include all pending lists in the latter.",
        "A notification that alone owns final unregister must still be serviced.",
        "Trace pre-exit, late events, final release and empty versus nonempty transaction state."),
    "hook_dispatch": Role(
        "A lifecycle operation bypasses a type-specific registration or unregistration callback.",
        "Route matching activation, removal and rollback through the same callback selection with the correct owning object.",
        "Retain any family-specific list handling and dormant state checks.",
        "Check repeated enable and disable transitions and partial registration failure."),
    "state_transition": Role(
        "A state change invalidates cached metadata or operation eligibility.",
        "Update the governing state at the transition boundary and refresh dependent state before publishing it.",
        "Keep retryable failures and already-completed transitions idempotent.",
        "Compare the state visible before, during and after the transition across all entry points."),
    "state_rollback": Role(
        "A fallible operation has tentatively updated visible state.",
        "Preserve old values and restore the coupled fields and ownership together on failure.",
        "Do not undo fields already committed or rolled back by another owner.",
        "Compare pre-call and post-error state, including pointers, flags and resource counts."),
    "config_publish": Role(
        "A mode becomes visible before its supporting facilities are ready.",
        "Defer publication until all dependent initialization succeeds and retain the previous safe mode on failure.",
        "Private construction may legitimately use a different interim mode.",
        "Verify externally observed state during each failure and after successful initialization."),
    "invalid_state": Role(
        "An operation assumes successful setup or a particular object state that some callers cannot guarantee.",
        "Validate the actual prerequisite before dispatch while holding the lock that protects the transition.",
        "Distinguish an existing object from permission to create one or a temporarily absent optional provider.",
        "Check rejected states, legal transitions and matching cleanup for each return."),
    "monotone_state": Role(
        "An operation is legal only before a one-way event in the object's lifetime.",
        "Use a durable record of the event instead of a transient queue or buffer condition.",
        "A distinguishable reset or fresh connection may restart the lifetime.",
        "Check initial admission and rejection after the event even if the queue has drained."),
    "quota_state": Role(
        "A background quota operation can run after disable or after an empty scan.",
        "Require evidence that the quota operation actually began before accessing its transaction state.",
        "A cancelled or empty scan may still owe a completion notification.",
        "Check early cancellation, no-work and partial progress against concurrent disable."),
    "retry_progress": Role(
        "An allocation pass can skip every candidate still waiting for cache population.",
        "Scope the retry flag to the current candidate and wait for real progress before repeating the search.",
        "Nonblocking passes must preserve their no-wait guarantee.",
        "Inspect retries after changing candidates, exhausting a pass and meeting the requested capacity."),
    "per_device": Role(
        "Several open instances share mutable device or queue state without common ownership.",
        "Move the state, synchronization and pending resources into each instance and thread it through callbacks.",
        "Keep genuinely shared registration infrastructure global.",
        "Check simultaneous opens, failure rollback and independent close operations."),
    "request_storage": Role(
        "A request parser reuses storage that can be replaced or freed by a different request.",
        "Allocate parser storage per request and associate its destructor with the last consumer.",
        "Preserve callers that need no parsed attributes and do not double-free transferred buffers.",
        "Check parse errors, deferred dumps and normal completion independently."),

    # Input contracts, representation and propagation
    "aggregate": Role(
        "An aggregate selector occupies a separate encoding from individual values.",
        "Recognize the exact aggregate before normal dispatch and reject ambiguous mixtures in every query path.",
        "True flag sets permit combinations and must retain their existing semantics.",
        "Check empty, ordinary, aggregate and mixed requests at each public entry."),
    "range": Role(
        "A selector or size reaches a consumer whose domain is narrower than its input type.",
        "Derive the legal domain from the table, parser policy or supported consumer range before indexing or conversion.",
        "Keep valid sentinel values and independent compatibility checks.",
        "Compare the first, last and first unsupported value against the consumer contract."),
    "scale": Role(
        "A value encodes a count or size using a signed or encoded exponent.",
        "Derive both exponent bounds from the format units and maximum representable output before shifting.",
        "Keep literal-count encodings separate from exponent encodings.",
        "Check negative, boundary and out-of-range values at their original signedness."),
    "mapping_range": Role(
        "A logical interval is derived from externally supplied endpoints and a fixed capacity or metadata reservation.",
        "Validate endpoints before subtraction, addition or alignment, including the empty device and full-width interval.",
        "A legitimate empty request can have separate semantics from a zero-capacity device.",
        "Check the inclusive end, one past the limit, minimum reservation and derived length for wraparound."),
    "extent_domain": Role(
        "Decoded filesystem offsets or lengths control record traversal within a bounded extent.",
        "Validate the next decoded position and rounded length against the containing object before advancing or merging.",
        "Keep independent extents separate when merging is optional and the combined length is unrepresentable.",
        "Check minimum size, exact boundary, field masks and all alternate decoders."),
    "signed_extent": Role(
        "A signed intermediate size can become negative or zero before an unsigned operation.",
        "Handle out-of-domain values in the original representation before conversion, allocation or division.",
        "Zero may be a valid sentinel requiring a separate successful path.",
        "Follow the full arithmetic chain through sign, units, alignment and the last consumer."),
    "allocation_size": Role(
        "Allocation bytes are computed as a product of variable dimensions.",
        "Use checked size arithmetic at each product and bound the result before narrowing or allocating.",
        "A saturated size is a failure indication and must not be truncated into a valid small allocation.",
        "Verify count, element width and final allocation bounds for all buffer variants."),
    "allocation_policy": Role(
        "Allocation constraints vary by context, object type or build policy.",
        "Carry the allocation intent to the policy decision and preserve context-specific reclaim or preallocation restrictions.",
        "A restriction for one allocation class must not disable safe unrelated classes.",
        "Compare ordinary and restricted callers including nested objects and configuration differences."),
    "allocation_failure": Role(
        "A supported allocation can fail under ordinary memory pressure or a large valid request.",
        "Use the documented failure, fallback or progress-aware retry path and honor caller warning policy.",
        "Do not hide an invariant violation or introduce a retry without a progress condition.",
        "Check the absent allocation before use and verify failure propagation and diagnostics separately."),
    "mask_index": Role(
        "An operation-specific numeric selector drives a bit operation.",
        "Check the admitted feature set for the current version and direction before computing its bit.",
        "Selectors below machine width can still be reserved. Preserve explicitly supported aliases.",
        "Compare every mask reader and writer with the per-mode legal selector set."),
    "id_domain": Role(
        "Public object identifiers overlap a signed allocator's error range.",
        "Carry the full identifier width separately from success or failure status through the registry.",
        "Preserve reserved mappings and narrower public interfaces.",
        "Trace the allocated identifier through lookup and deletion without sign conversion."),
    "id_protocol": Role(
        "The same allocator serves automatic and exact identifier requests.",
        "Use a bounded automatic range and an exact insertion for explicit requests, consuming the result only on success.",
        "Preserve existing reuse and duplicate error behavior.",
        "Check both lower and upper endpoint conventions and output assignment on failure."),
    "descriptor_count": Role(
        "A descriptor count determines a downstream index or mask width.",
        "Require enough entries for each fixed index and cap variable counts at the downstream representation.",
        "Count validation cannot substitute for the descriptor byte-length check.",
        "Check both the actual number of entries and the width of the consuming field."),
    "descriptor_paths": Role(
        "Alternative descriptor parsers populate the same consumer field.",
        "Enforce its invariant in every format and direction before storing the parsed result.",
        "Do not assume one format's field offset or count encoding in another format.",
        "Trace alternate parsers and their independent input and output fields."),
    "group_count": Role(
        "Group construction needs at least one element even when the input length is aligned.",
        "Validate nonzero element count at parsing and construction boundaries before computing member-dependent state.",
        "Keep valid empty query, deletion or reset operations separate from creation.",
        "Check empty, misaligned and single-member input and alternate constructor callers."),
    "frame_length": Role(
        "A packet subtype or transport offset selects a variable header field.",
        "Check the end of the exact accessed field against available data before reading the field or deriving further offsets.",
        "Retain valid short forms and the established dispatch behavior for unhandled traffic.",
        "Trace the earliest field access, alternate frame formats and the short-input exit."),
    "input_length": Role(
        "A fixed header is followed by a mandatory variable field.",
        "Require the fixed prefix and minimum trailing bytes before computing a terminator or variable offset.",
        "An optional absent suffix can follow an independent decoding path.",
        "Check length at the prefix, the minimum legal suffix and any last-byte write."),
    "iterator_limit": Role(
        "A traversal consumes input and output capacities at potentially different rates.",
        "Bound each iteration by remaining source and destination capacity and advance only on successful consumption.",
        "A zero-copy or splice path may consume the iterator through another helper.",
        "Match each increment and copy size to the capacity checked on that path."),
    "string": Role(
        "A path lookup requires a nonempty name supplied through a pointer.",
        "Check both pointer presence and the first byte before passing a required path to the lookup API.",
        "Preserve interfaces that explicitly allow an empty path.",
        "Check missing and empty names and retain the original valid lookup behavior."),
    "identity": Role(
        "A received identifier represents a real peer rather than an arbitrary address.",
        "Apply the protocol's complete peer validity check independently of self-identity comparisons.",
        "Group destinations and wildcard selectors can follow different validity rules.",
        "Check peer and destination roles before rejecting any address class."),
    "representation": Role(
        "The producer can encode data differently from the representation expected by its consumer.",
        "Select the representation by its documented type and ABI, then verify the complete consumer chain.",
        "A small object can still require pointer storage. Preserve supported inline scalar variants.",
        "Check parser, serializer, release and structure offsets against each other."),
    "device_type": Role(
        "A specialized consumer assumes a specific device, file or channel subtype.",
        "Establish the actual object type before subtype-specific access and retain that identity through cleanup.",
        "Keep ordinary objects and supported architecture-specific mode encodings valid.",
        "Check subtype construction, access and teardown against the same discriminator."),
    "credentials": Role(
        "A request contains an embedded userspace pointer whose interpretation depends on caller context.",
        "Verify the credential and address-domain prerequisites at the entry that interprets the pointer.",
        "Do not impose pointer-specific restrictions on independent inline data formats.",
        "Check the original opener, current caller and actual address domain before the first copy."),
    "op_policy": Role(
        "The legal representation or transition varies with a protocol or mode.",
        "Propagate the true mode to the common validator and limit exceptions to callers with that mode.",
        "Keep the default mode's stricter constraints and other protocol behavior intact.",
        "Check each caller and the corresponding decoder or capability predicate."),
    "options": Role(
        "Two operation flags or configuration modes interact at a common entry.",
        "Separate the modes by their documented side effects and apply defaults only where the mode permits.",
        "Preserve independent flags, immutable state and legitimate combinations.",
        "Compare each individual option, combined requests and subsequent state queries."),
    "conditional_build": Role(
        "An optional facility is referenced by paths compiled without its implementation.",
        "Locate the controlling build option and guard all dependent uses consistently with the existing fallback.",
        "Keep configuration-independent setup and cleanup reachable.",
        "Inspect declarations, all callers and fallback branches in both configurations."),
    "diagnostic": Role(
        "An expected external failure takes an internal invariant warning path.",
        "Separate ordinary failures from impossible internal states while retaining safe error handling and useful diagnostics.",
        "Do not suppress an invariant warning if the underlying invalid operation is still reachable.",
        "Check the predicate, return code, rate limiting and behavior of valid requests."),
    "metadata_error": Role(
        "A required metadata lookup fails or a mandatory disk object has an invalid representation.",
        "Use the current layer's corruption status and follow its translation through each caller to the public I/O result.",
        "Optional holes, normal cache misses and allocation failures require their own statuses.",
        "Inspect the actual error producer, intermediate translation and final observable result."),
    "metadata_inode": Role(
        "A special-purpose filesystem inode has a more restrictive representation than ordinary inodes.",
        "Check the metadata role and permitted shape at the shared decode point before ordinary consumers interpret it.",
        "Do not reject legitimate ordinary file or directory types.",
        "Trace all reserved inode readers and their error cleanup."),
    "metadata_flags": Role(
        "Disk metadata shares a bit field with runtime-only state.",
        "Filter runtime-only bits at every load or reload boundary, retaining valid persistent flags.",
        "Do not clear runtime state established by a later verified transition.",
        "Compare mount, remount and independent import paths."),
    "errno_contract": Role(
        "A shared lookup has multiple documented miss and failure conventions.",
        "Follow the producer's actual return set and translate only the expected status at the owning layer.",
        "An optional absence and a missing required object can have different meanings.",
        "Compare ordinary success, absent input and propagated errors in each caller."),
    "return_contract": Role(
        "The new failure exit changes observable dispatch or completion semantics.",
        "Preserve downstream handling, partial progress and the status expected by the caller when rejecting invalid input.",
        "A locally unsupported operation may still need to reach a fallback consumer.",
        "Compare continuation, reply behavior and status for legal, malformed and unhandled requests."),
    "error_count": Role(
        "An operation returns byte counts as well as error codes.",
        "Separate failed reads from successful byte counts and return the final operation's status to its caller.",
        "Keep any explicit short-success convention.",
        "Check negative, zero and partial returns through each accounting update."),
    "write_commit": Role(
        "A fallible or short write can update persistent length accounting.",
        "Derive stored length from committed progress under the metadata lock after a successful write.",
        "A failed attempt does not justify expanding length to the requested end.",
        "Inspect partial and unsuccessful writes, inline conversion and exact final size."),
    "migration_pte": Role(
        "Small-page accounting can observe a migration entry.",
        "Pass the migration marker through small-page accounting and avoid map counts without a stable mapping.",
        "Preserve ordinary present-entry accounting and unrelated swap types.",
        "Trace PTE conversion to every count consumer."),
    "migration_pmd": Role(
        "Huge-page accounting can observe a migration entry.",
        "Track migration through the huge-page path before sampling any map counts.",
        "Keep normal compound mapping semantics where the entry is stable.",
        "Trace the PMD path and any independent summary readers."),
    "headroom": Role(
        "Encapsulation can require more leading space than the device advertises.",
        "Compute the reservation at binding using lower-link requirements and all wrapper headers, with the established no-link fallback.",
        "Avoid counting a header twice or replacing independent copy-on-write checks.",
        "Trace setup and rebind through advertised reservation, allocation and transmit."),
    "skb_header": Role(
        "A transmit entry receives an Ethernet frame with no reliable saved MAC offset.",
        "Establish the offset when packet data begins at the Ethernet header, before offset-based access.",
        "A path that has already removed the header must preserve its saved location.",
        "Inspect direct and ordinary transmission, redirects and the first header access on each path."),
    "pull_order": Role(
        "A header access depends on packet position or linearization that can change during a pull.",
        "Ensure the required bytes are accessible, advance data in the correct order and refresh any derived pointers.",
        "Offsets relative to a saved header may use different reference points.",
        "Check every access before and after packet movement or reallocation."),
    "checksum_field": Role(
        "Partial checksum metadata is consumed after packet position changes.",
        "Validate the checksum start itself against the new packet layout under partial checksum mode.",
        "The transport header can describe a different offset and other checksum modes have distinct requirements.",
        "Trace the exact offset used by the checksum operation after each pull."),
    "skb_metadata": Role(
        "A secondary packet path publishes a buffer without the common ancillary metadata setup.",
        "Run the shared metadata initializer before enqueue and return failures through packet cleanup.",
        "Only transfer metadata supported by the secondary path.",
        "Check every queued buffer has the destructor state needed for its own metadata."),
    "first_buffer": Role(
        "One logical send can emit several buffers but transfer descriptors only once.",
        "Record whether descriptors have already moved and pass them to the first actual buffer.",
        "Credentials and other per-buffer metadata can still be required on every buffer.",
        "Check the zero-iteration normal loop and the separate final buffer."),
    "output_pair": Role(
        "A serializer consumes per-protocol state that a default query must supply.",
        "Resolve the selected protocol's actual namespace state before serialization, including alternative registered protocols.",
        "Do not substitute an unrelated default for an unsupported protocol.",
        "Trace every advertised protocol from lookup to the output callback."),
    "presence": Role(
        "A dependent provider can be absent when device attributes are queried.",
        "Check that the provider exists and satisfies the consumer contract before reading its properties.",
        "A missing provider differs from a provider returning zero-valued fields.",
        "Check absent and present providers while retaining unrelated output."),
    "optional_group": Role(
        "Several output attributes describe the same optional provider.",
        "Emit the related group only with valid provider state while preserving unrelated output and error cleanup.",
        "Keep mandatory fields and explicitly defined unknown-value encodings.",
        "Compare output and serialization errors with and without the provider."),
    "poll_admission": Role(
        "A common completion path infers pollability from a request flag or retained file slot.",
        "Admit polling only for requests with a live pollable operation and route completed or synchronous requests appropriately.",
        "Preserve asynchronous polling and valid inline operations.",
        "Trace the admission predicate into the actual completion and cleanup paths."),
}

# A directed edge states a logical prerequisite. It does not authorize
# inventing a missing operation without independently checking target code.
DEPENDENCIES = frozenset({
    ("waiter_state", "queue_admission"),
    ("async_cleanup", "async_reader_exit"),
})

# Only complementary responsibilities may be combined. Tuples represent
# undirected pairs here and in CONFLICTS. The caller still checks site identity.
COMPLEMENTS = DEPENDENCIES | {
    ("worker_owner", "worker_wait"), ("partial_init", "acquired_stage"),
    ("partial_init", "state_rollback"), ("acquired_stage", "registration_rollback"),
    ("dev_lifetime", "minor_lifetime"), ("dev_lifetime", "registration_rollback"),
    ("minor_lifetime", "registration_rollback"), ("descriptor_count", "descriptor_paths"),
    ("metadata_inode", "metadata_error"), ("metadata_error", "errno_contract"),
    ("file_ownership", "poll_admission"), ("poll_admission", "worker_wait"),
    ("rcu_walk", "rcu_effect"), ("rcu_walk", "error_exit"), ("rcu_walk", "lock_context"),
    ("rcu_walk", "config_publish"), ("rcu_walk", "id_protocol"), ("rcu_walk", "id_domain"),
    ("irq_wait", "irq_peers"), ("freeze_caller", "freeze_worker"),
    ("hook_dispatch", "state_rollback"), ("lookup_exit", "error_exit"),
    ("lock_context", "error_exit"), ("lock_context", "state_rollback"),
    ("frame_length", "op_policy"), ("frame_length", "return_contract"),
    ("skb_header", "pull_order"), ("checksum_field", "pull_order"),
    ("id_domain", "id_protocol"), ("presence", "optional_group"),
    ("migration_pte", "migration_pmd"), ("async_buffer", "teardown_order"),
    ("release_owner", "teardown_order"), ("invalid_state", "teardown_order"),
    ("ref_balance", "lock_order"), ("group_count", "invalid_state"),
    ("double_release", "list_reference"), ("error_count", "return_contract"),
    ("allocation_size", "range"), ("iterator_limit", "signed_extent"),
    ("range", "signed_extent"), ("representation", "input_length"),
    ("skb_metadata", "first_buffer"), ("exclusive_claim", "error_exit"),
    ("request_storage", "error_exit"), ("flush_order", "state_transition"),
    ("state_transition", "teardown_order"), ("device_type", "invalid_state"),
}

CONFLICTS = frozenset({
    # An optional provider can be absent. A mandatory name cannot.
    ("optional_group", "string"),
    # These alternatives describe *the same owner and the same exit*.
    ("worker_owner", "release_owner"), ("release_owner", "double_release"),
    ("worker_wait", "async_cleanup"),
})


def peers(role: str, edges: frozenset[tuple[str, str]]) -> tuple[str, ...]:
    """Return neighbors for the explicitly undirected relationship sets."""
    return tuple(sorted(b if a == role else a for a, b in edges if role in (a, b)))
