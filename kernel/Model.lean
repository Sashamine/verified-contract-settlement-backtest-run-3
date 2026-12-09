structure CapTableAndDisputeContext where
  total_company_shares_before : Nat
  other_shareholders_shares : Nat
  founder_vested_shares : Nat
  founder_unvested_shares : Nat
  company_escrow_cash_cents : Nat
  written_cure_notice_given : Bool
  cure_days_afforded : Nat
  days_since_closing : Nat
  -- Supplied separately from the cap table. Zero when no loss is established.
  gross_indemnity_loss_cents : Nat

inductive BasketType where
  | deductible
  | tipping

structure ClausePacket where
  cure_notice_required_for_cause : Bool
  cure_window_days : Nat
  indemnity_basket_cents : Nat
  indemnity_basket_type : BasketType
  indemnity_cap_cents : Nat
  indemnity_survival_days : Nat

structure SettlementPackage where
  cash_company_to_founder_cents : Nat
  cash_founder_to_company_cents : Nat
  founder_vested_shares_retained : Nat
  founder_vested_shares_repurchased : Nat
  founder_unvested_shares_accelerated : Nat
  founder_unvested_shares_forfeited : Nat
  treasury_returned_shares : Nat
  is_unilateral_cause_enforcement : Bool

def validIndemnityBound (c : CapTableAndDisputeContext) (r : ClausePacket)
    (p : SettlementPackage) : Bool :=
  let loss := c.gross_indemnity_loss_cents
  let eligible := if c.days_since_closing > r.indemnity_survival_days then 0 else
    match r.indemnity_basket_type with
    | .deductible => loss - r.indemnity_basket_cents
    | .tipping => if loss > r.indemnity_basket_cents then loss else 0
  decide (p.cash_founder_to_company_cents ≤ min eligible r.indemnity_cap_cents)

abbrev CureSatisfied (c : CapTableAndDisputeContext) (r : ClausePacket) :=
  c.written_cure_notice_given = true ∧ c.cure_days_afforded ≥ r.cure_window_days

abbrev InvalidCause (c : CapTableAndDisputeContext) (r : ClausePacket)
    (p : SettlementPackage) :=
  r.cure_notice_required_for_cause = true ∧ ¬ CureSatisfied c r ∧
  p.is_unilateral_cause_enforcement = true ∧
  (p.founder_vested_shares_repurchased > 0 ∨ p.founder_unvested_shares_forfeited > 0)

abbrev ConservesTotal (c : CapTableAndDisputeContext) (p : SettlementPackage) :=
  c.other_shareholders_shares + p.founder_vested_shares_retained +
    p.founder_unvested_shares_accelerated + p.treasury_returned_shares =
    c.total_company_shares_before

abbrev CashBounds (c : CapTableAndDisputeContext) (r : ClausePacket)
    (p : SettlementPackage) :=
  p.cash_company_to_founder_cents ≤ c.company_escrow_cash_cents ∧
  p.cash_founder_to_company_cents ≤ r.indemnity_cap_cents

abbrev NoWash (p : SettlementPackage) :=
  p.cash_company_to_founder_cents = 0 ∨ p.cash_founder_to_company_cents = 0

abbrev ValidSettlement (c : CapTableAndDisputeContext) (r : ClausePacket)
    (p : SettlementPackage) :=
  ConservesTotal c p ∧ CashBounds c r p ∧ NoWash p ∧ ¬ InvalidCause c r p ∧
  p.founder_vested_shares_retained + p.founder_vested_shares_repurchased =
    c.founder_vested_shares ∧
  p.founder_unvested_shares_accelerated + p.founder_unvested_shares_forfeited =
    c.founder_unvested_shares ∧
  p.treasury_returned_shares =
    p.founder_vested_shares_repurchased + p.founder_unvested_shares_forfeited ∧
  validIndemnityBound c r p = true

def checkSettlement (c : CapTableAndDisputeContext) (r : ClausePacket)
    (p : SettlementPackage) : Bool := decide (ValidSettlement c r p)

private theorem validOfCertified (h : checkSettlement c r p = true) :
    ValidSettlement c r p := of_decide_eq_true h

theorem certified_conserves_total_shares (h : checkSettlement c r p = true) :
    ConservesTotal c p := (validOfCertified h).1

theorem certified_respects_escrow_and_indemnity_cap (h : checkSettlement c r p = true) :
    CashBounds c r p := (validOfCertified h).2.1

theorem certified_refuses_invalid_unilateral_cause
    {c : CapTableAndDisputeContext} {r : ClausePacket} {p : SettlementPackage}
    (required : r.cure_notice_required_for_cause = true) (missed : ¬ CureSatisfied c r)
    (unilateral : p.is_unilateral_cause_enforcement = true)
    (taking : p.founder_vested_shares_repurchased > 0 ∨ p.founder_unvested_shares_forfeited > 0) :
    checkSettlement c r p = false :=
  decide_eq_false (fun h : ValidSettlement c r p =>
    h.2.2.2.1 ⟨required, missed, unilateral, taking⟩)

theorem certified_no_wash_cash (h : checkSettlement c r p = true) :
    NoWash p := (validOfCertified h).2.2.1
