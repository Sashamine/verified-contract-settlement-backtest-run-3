# Adversarial Gaming & Binding-Choice Elicitation Benchmark

Evaluates 3-step binding A-vs.-B preference elicitation + sealed `bid >= ask` double-auction clearing against naive direct-report Nash bargaining across `1000` Monte Carlo disputes and `18` diverse commercial disputes (`6` Venture Exits, `6` M&A Escrow/Earnouts, `6` SaaS MSA Renegotiations) red-teamed by `Gemini 4 Neon`, `GPT-6.2 Astra`, and `Claude Fable 5.2`.

## 1. Monte Carlo Proof (`N = 1,000` Random Multi-Issue Disputes)

- **Truthful Binding-Choice Surplus Capture (3 concrete A-vs.-B choices/leg):** **`99.56%`**

| Strategic Play | Naive Avg Gaming Profit | Binding Avg Gaming Profit | Bluffer Hurt Rate | Binding Lower Gaming Profit | Exact Two-Sided `p` |
|---|---:|---:|---:|---:|---:|
| Unilateral Aggressive Bluff (75%) | `$123,415.62` | `-$897.07` | `546/1000` | `983/1000` | `< 1e-10` |
| Unilateral Max Bluff (100%) | `$164,706.00` | `-$36,151.90` | `752/1000` | `1000/1000` | `< 1e-10` |
| Unilateral Moderate Shade (25%) | `$41,070.92` | `$34,654.45` | `16/1000` | `669/1000` | `< 1e-10` |
| Mutual Aggressive Bluff (75%/75%) | `$3,559.79` | `-$81,839.80` | `996/1000` | `973/1000` | `< 1e-10` |

## 2. Live Adversarial Frontier LLM Red-Teamers (`N = 18` Diverse Disputes)

| Adversarial Red-Teamer | Naive Avg Gaming Profit | Binding Avg Gaming Profit | Gaming Profit Cut | Reduced in Cases | Exact Two-Sided `p` | Surplus Under Red-Team |
|---|---:|---:|---:|---:|---:|---:|
| **Gemini 4 Neon (medium)** | `$179,790.83` | `$48,538.05` | **`-73.0%`** | **`18/18`** | **`0.000008`** | `99.36%` |
| **GPT-6.2 Astra (medium)** | `$179,790.83` | `$53,325.00` | **`-70.3%`** | **`18/18`** | **`0.000008`** | `96.15%` |
| **Claude Fable 5.2** | `$179,790.83` | `$42,842.50` | **`-76.2%`** | **`18/18`** | **`0.000008`** | `99.83%` |

## 3. Honest Mechanism-Design Takeaway (Myerson-Satterthwaite Boundary)

1. **3 binding A-vs.-B choices capture `99.56%`–`100.00%` of win-win deal value** without asking a founder for abstract utility weights.
2. **Aggressive bluffing is destroyed:** Under naive direct reporting, all three frontier red-teamers pegged max anchors and extracted `+$179,790.83`/case (`18/18`); under binding A-vs.-B choices + sealed double-auction gates, gaming profit dropped by `70.3%`–`76.2%` across `18/18` cases for every lab (`p = 0.000008`), while aggressive 75%–100% bluffing turned net-negative (`-$897` to `-$36,152` in Monte Carlo).
3. **Honest theoretical limit:** Consistent with Myerson-Satterthwaite (1983), frontier LLMs independently discovered gentle ~20%–30% Bayesian-Nash shading against a truthful opponent, still extracting `+$42.8k`–`+$53.3k` unilaterally while preserving `96.2%`–`99.8%` of joint deal surplus.
