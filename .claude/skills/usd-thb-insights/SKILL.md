---
name: usd-thb-insights
description: Answer questions about the USD/THB rates this project has stored, and what they mean for the Thai gold price, without changing any data. Use for questions like "what is the latest rate", "did the baht weaken this week", "high and low of the last 20 business days", "is the data up to date", or "how much does this FX move change the gold price per baht-weight".
allowed-tools: Bash(uv run bot-api-report:*)
---

# USD/THB insights

Turn the stored rates into a short answer a trader, analyst or manager can act on.
Every number comes from `bot-api-report`, which is tested code. Do not compute rates,
changes or gold prices yourself: quote the report.

## Steps

1. Run the report. Add `--spot <USD per troy oz>` only when the user gave a gold spot price.
   Add `--points N` when they ask about a different number of business days.

   ```
   uv run bot-api-report
   uv run bot-api-report --spot 4000
   ```

   Exit code 1 means there is no usable data yet: tell the user to run `uv run bot-api-daily`.
   Exit code 2 means a bad argument or setting: fix the arguments, do not retry blindly.

2. Check `freshness` before answering:
   - `last_run.status` is `failed` → start with one line saying the last run failed, and quote `error`.
   - `days_since_latest` is more than 4 → say the data may be stale, unless a long Thai holiday
     explains it.
   - Today's rate missing is normal when BOT has not published it yet. Do not call it an error.

3. Answer the question that was asked, in the user's language, in 3 to 5 lines:
   - the latest rate with its date,
   - the move they asked about (`day_change` or `window_change`), with its direction,
   - the range (`low`, `high`) only if it helps,
   - the gold effect (`gold`) only if they gave a spot price.

## Reading the numbers

- The unit is **THB per 1 USD**. A higher number means the **baht weakened** (a dollar costs
  more baht); a lower number means it strengthened. The report's `baht` field already says which.
- Only business days exist. A missing date is a weekend or bank holiday, not lost data.
- Always give the date next to a rate.
- Gold figures are estimates from `spot x USD/THB x 0.473`, before dealer premium and spread.
  Say "about" and say they are estimates.

## Never

- Invent a spot price. If the user asks about gold without one, ask for it.
- Write to the database, run the pipeline, or read `.env`. Running the pipeline calls the BOT API;
  do it only when the user asks for fresh data.
- Give buy or sell advice. Describe what moved and by how much.

## Example

User: "ค่าเงินบาทช่วงนี้เป็นไง ถ้าทอง spot 4,000 ดอลลาร์ ราคาทองไทยกระทบแค่ไหน"

Run `uv run bot-api-report --spot 4000`, then answer from its fields:

> ล่าสุด 11 ธ.ค. 2026 อยู่ที่ 34.014 บาทต่อดอลลาร์ บาทอ่อนค่าลง 0.238 บาท (+0.70%)
> ใน 20 วันทำการ นับจาก 12 พ.ย. ช่วงนี้แกว่งระหว่าง 33.776–34.025
> ที่ spot 4,000 ดอลลาร์ ค่าเงินที่อ่อนลงนี้ดันราคาทองไทยขึ้นประมาณ 450 บาทต่อบาททองคำ
> และทุก 0.10 บาทที่ค่าเงินขยับ ราคาทองขยับประมาณ 189 บาท (ประมาณการ ยังไม่รวมค่าพรีเมียมและส่วนต่างราคา)
