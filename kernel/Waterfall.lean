/-
  Universal Formal Verification Kernel for Multi-Tranche Waterfalls & Piecewise Contract Clauses
  (Lean 4.36.0, zero sorryAx, zero native_decide, zero external dependencies).

  Unlike per-instance checkers, every theorem below is universally quantified (∀) over ALL
  possible exit valuations, tranche cap schedules, profit amounts, default counts, and holdover days.
-/

def sumList : List Nat → Nat
  | [] => 0
  | x :: xs => x + sumList xs

/-- Sequential senior-to-junior distribution waterfall returning (senior payouts, residual equity). -/
def distribute : List Nat → Nat → List Nat × Nat
  | [], rem => ([], rem)
  | c :: cs, rem =>
      let paid := min c rem
      let rest := distribute cs (rem - paid)
      (paid :: rest.1, rest.2)

/-- Pairwise ≤ predicate on two payout lists. -/
def listLe : List Nat → List Nat → Prop
  | [], [] => True
  | x :: xs, y :: ys => x ≤ y ∧ listLe xs ys
  | _, _ => False

/-- Theorem 1 (Universal Conservation): For ALL tranche cap schedules and ALL exit valuations V,
    100% of proceeds are conserved across senior tranches plus residual equity. -/
theorem waterfall_conserves_proceeds (caps : List Nat) (V : Nat) :
    sumList (distribute caps V).1 + (distribute caps V).2 = V := by
  induction caps generalizing V with
  | nil =>
      simp [distribute, sumList]
  | cons c cs ih =>
      simp only [distribute, sumList]
      have h := ih (V - min c V)
      omega

/-- Theorem 2 (Universal Cap Respect): For ALL exit valuations V, no senior tranche ever exceeds its cap. -/
theorem waterfall_respects_caps (caps : List Nat) (V : Nat) :
    listLe (distribute caps V).1 caps := by
  induction caps generalizing V with
  | nil =>
      simp [distribute, listLe]
  | cons c cs ih =>
      simp only [distribute, listLe]
      exact ⟨Nat.min_le_left c V, ih (V - min c V)⟩

/-- Theorem 3 (Universal Absolute Priority): If residual junior equity receives > 0,
    EVERY senior tranche ahead of it has been paid its exact 100% contractual cap. -/
theorem waterfall_absolute_priority_residual (caps : List Nat) (V : Nat)
    (hres : (distribute caps V).2 > 0) :
    (distribute caps V).1 = caps := by
  induction caps generalizing V with
  | nil =>
      simp [distribute]
  | cons c cs ih =>
      simp only [distribute] at hres ⊢
      have hcons := waterfall_conserves_proceeds cs (V - min c V)
      have hpaid : min c V = c := by omega
      have htail := ih (V - min c V) hres
      rw [htail, hpaid]

/-- Theorem 4 (Universal Monotonicity — Residual): Higher exit proceeds never reduce residual payout. -/
theorem waterfall_monotone_residual (caps : List Nat) (V1 V2 : Nat) (hle : V1 ≤ V2) :
    (distribute caps V1).2 ≤ (distribute caps V2).2 := by
  induction caps generalizing V1 V2 with
  | nil =>
      simpa [distribute] using hle
  | cons c cs ih =>
      simp only [distribute]
      apply ih
      omega

/-- Theorem 5 (Universal Monotonicity — Every Senior Tranche): Higher exit proceeds never reduce any tranche payout. -/
theorem waterfall_monotone_tranches (caps : List Nat) (V1 V2 : Nat) (hle : V1 ≤ V2) :
    listLe (distribute caps V1).1 (distribute caps V2).1 := by
  induction caps generalizing V1 V2 with
  | nil =>
      simp [distribute, listLe]
  | cons c cs ih =>
      simp only [distribute, listLe]
      refine ⟨by omega, ih (V1 - min c V1) (V2 - min c V2) (by omega)⟩

/-
  Piecewise Commercial Lease Clauses (Grounded in SEC Form 8-K Exhibit 10.1, Accession 0001193125-25-201353)
  - Section 12.6 (p. 35): 50% sublease profit to Landlord when no Event of Default has occurred.
  - Section 12.7(E) (p. 36): 100% sublease profit to Landlord on or after any Event of Default (d >= 1).
  - Section 16.18 (p. 60): Holdover rate = 150% for first 30 days, 200% thereafter.
-/

def subleaseLandlordShare (profit priorDefaults : Nat) : Nat :=
  if priorDefaults ≥ 1 then profit else profit / 2

def subleaseTenantShare (profit priorDefaults : Nat) : Nat :=
  profit - subleaseLandlordShare profit priorDefaults

/-- Theorem 6 (Universal Sublease Profit Conservation): Landlord + Tenant shares always equal 100% of profit. -/
theorem sublease_profit_conserved (profit priorDefaults : Nat) :
    subleaseLandlordShare profit priorDefaults + subleaseTenantShare profit priorDefaults = profit := by
  simp only [subleaseTenantShare, subleaseLandlordShare]
  split <;> omega

/-- Theorem 7 (Universal Section 12.7(E) Default Confiscation): Any prior Event of Default (d >= 1)
    permanently shifts 100% of sublease profits to Landlord and 0 to Tenant for ALL profit values. -/
theorem section_12_7E_default_confiscation (profit d : Nat) (hd : d ≥ 1) :
    subleaseTenantShare profit d = 0 ∧ subleaseLandlordShare profit d = profit := by
  unfold subleaseTenantShare subleaseLandlordShare
  simp [hd]

def holdoverWeightedDays (days : Nat) : Nat :=
  if days ≤ 30 then 150 * days else 150 * 30 + 200 * (days - 30)

/-- Theorem 8 (Universal Section 16.18 Holdover Monotonicity): Holdover weighted charge is monotonically
    non-decreasing across the 30-day 150% -> 200% step breakpoint for ALL holdover durations. -/
theorem section_16_18_holdover_monotone (d1 d2 : Nat) (hle : d1 ≤ d2) :
    holdoverWeightedDays d1 ≤ holdoverWeightedDays d2 := by
  unfold holdoverWeightedDays
  split <;> split <;> omega
