"""A decision file for the environment-read check: one Decision with clauses, and the shapes that have none."""

from __future__ import annotations

DECISION = """## Decision 226: A problem with a list

**Problem:**
1. Slow.

**Decision:** Make it fast. The limit is
1500. No more.

## Decision 227: Two that name another one first

**Problem:** It is as **Decision 7:** says.
1. Slow.

**Decision:** Make it fast.

## Decision 228: The same with no colon

**Problem:** It is as **Decision 7** says.

**Options considered:**
1. Fast.

**Decision:** Make it fast.

## Decision 229: One with no text of its own

**Decision:**
**Options considered:** One.
1. Fast.

## Decision 230: One whose text opens in bold

**Decision:** **Make it fast.**
1. Now.

## Decision 231: One whose text its problem already says

**Problem:** 1. Now.

**Decision:**
1. Now.

## Decision 232: One with a problem only

**Problem:** Slow.

## Decision 224: One home per kind of setting

**Decision:**
1. Kinds.
2. Homes.
3. Precedence.

---
4. A note after the Decision's text.

**Options considered:**
1. One file.
2. Two files.
3. Three files.
4. Four files.
"""
