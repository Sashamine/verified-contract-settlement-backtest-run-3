/-
  Domain-agnostic DealGraph formal constraint kernel (Lean 4.36.0).
  Verifies arbitrary multi-lever commercial packages against linear, budget,
  and cross-clause conditional red-line constraints with zero domain-specific code.
-/

def getVal (vals : List Int) (idx : Nat) : Int :=
  match vals[idx]? with
  | some v => v
  | none => 0

def evalLinear (vals : List Int) (terms : List (Nat × Int)) : Int :=
  terms.foldl (fun acc t => acc + t.2 * getVal vals t.1) 0

inductive DealConstraint where
  | varBounds (idx : Nat) (lo hi : Int)
  | weightedSumLe (terms : List (Nat × Int)) (limit : Int)
  | impliesLe (condIdx : Nat) (condMin : Int) (targetIdx : Nat) (maxVal : Int)
  | impliesGe (condIdx : Nat) (condMin : Int) (targetIdx : Nat) (minVal : Int)

def holdsConstraint (vals : List Int) : DealConstraint → Prop
  | .varBounds idx lo hi => lo ≤ getVal vals idx ∧ getVal vals idx ≤ hi
  | .weightedSumLe terms limit => evalLinear vals terms ≤ limit
  | .impliesLe cIdx cMin tIdx maxV => getVal vals cIdx ≥ cMin → getVal vals tIdx ≤ maxV
  | .impliesGe cIdx cMin tIdx minV => getVal vals cIdx ≥ cMin → getVal vals tIdx ≥ minV

def checkConstraint (vals : List Int) : DealConstraint → Bool
  | .varBounds idx lo hi => decide (lo ≤ getVal vals idx ∧ getVal vals idx ≤ hi)
  | .weightedSumLe terms limit => decide (evalLinear vals terms ≤ limit)
  | .impliesLe cIdx cMin tIdx maxV => decide (getVal vals cIdx ≥ cMin → getVal vals tIdx ≤ maxV)
  | .impliesGe cIdx cMin tIdx minV => decide (getVal vals cIdx ≥ cMin → getVal vals tIdx ≥ minV)

def checkDeal (vals : List Int) (cs : List DealConstraint) : Bool :=
  cs.all (checkConstraint vals)

theorem checkConstraint_sound (vals : List Int) (c : DealConstraint)
    (h : checkConstraint vals c = true) : holdsConstraint vals c := by
  cases c with
  | varBounds idx lo hi =>
      simp only [holdsConstraint, checkConstraint] at h ⊢
      exact of_decide_eq_true h
  | weightedSumLe terms limit =>
      simp only [holdsConstraint, checkConstraint] at h ⊢
      exact of_decide_eq_true h
  | impliesLe cIdx cMin tIdx maxV =>
      simp only [holdsConstraint, checkConstraint] at h ⊢
      exact of_decide_eq_true h
  | impliesGe cIdx cMin tIdx minV =>
      simp only [holdsConstraint, checkConstraint] at h ⊢
      exact of_decide_eq_true h

theorem certified_deal_satisfies_all (vals : List Int) (cs : List DealConstraint)
    (h : checkDeal vals cs = true) : ∀ c ∈ cs, holdsConstraint vals c := by
  intro c hc
  have hAll : ∀ x ∈ cs, checkConstraint vals x = true := List.all_eq_true.mp h
  exact checkConstraint_sound vals c (hAll c hc)
