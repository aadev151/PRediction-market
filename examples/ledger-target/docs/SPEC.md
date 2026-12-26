# Ledger service: public spec

An in-memory, double-entry ledger. All amounts are integers in minor units (cents). Time is a number of seconds.

- **Money.** `parse_amount("12.34")` gives 1234; at most two decimals; negatives and junk raise `ValueError`.
  `split(amount, weights)` returns parts that always add up to the amount. `convert(amount, rate)` rounds half to even.
- **Balances.** The sum of all account balances is always 0 (the `external` account goes negative on deposits).
  `available` = balance minus active holds. A customer account never goes below zero, and money on hold can't be spent.
- **Transfers.** A transfer costs the sender `amount + fee`. The fee is 1% of the amount rounded half to even, at least 1,
  and goes to the `fees` account. A transfer needs `available >= amount + fee`. A failed transfer changes nothing and
  publishes nothing.
- **Idempotency.** Repeating a request with the same key returns the first result without moving money again. Reusing a
  key with different parameters raises `Conflict`. A request that failed can be retried with the same key.
- **Refunds.** Up to the transferred amount in total (partial refunds add up). The fee is not refunded.
- **Holds.** A hold expires at `expires_at` (at that second it no longer counts). Capturing takes at most the held amount
  and releases the rest. A hold can be captured or released once.
- **Listing.** Entries are listed oldest first in pages; following `next_cursor` until it is None yields every entry
  exactly once, even if new entries arrive in between.
- **Statements.** A statement covers `start <= t < end`. `closing = opening + sum(entries)`, and the closing balance of
  one period is the opening balance of the next.
- **Access.** Owners can read and spend from their accounts. Auditors can read every account and spend from none.
  Suspended users can do nothing.
- **Events.** Subscribers get each committed movement once, after it is committed. A failing subscriber doesn't undo the
  movement or stop the other subscribers.
