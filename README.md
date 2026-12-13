# bot-api-daily

**ภาษาไทย** · [English](README.en.md)

[![CI](https://github.com/amon1911/bot-api-daily/actions/workflows/ci.yml/badge.svg)](https://github.com/amon1911/bot-api-daily/actions/workflows/ci.yml)

งาน ETL ขนาดเล็กที่รันวันละครั้ง: ดึง**อัตราอ้างอิง USD/THB ของธนาคารแห่งประเทศไทย**
(อัตราถัวเฉลี่ยถ่วงน้ำหนักระหว่างธนาคาร หน่วยเป็นบาทต่อ 1 ดอลลาร์) แล้วเพิ่ม
**20 จุดข้อมูลล่าสุด**ต่อท้ายลงฐานข้อมูล SQLite ในเครื่อง

```
BOT API ──Extract──► (period, rate) pairs ──Transform──► 20 validated rows ──Load──► SQLite
```

- **รันซ้ำได้ปลอดภัย (idempotent):** รันกี่ครั้งก็ได้ วันเดียวกันจะไม่ถูกบันทึกซ้ำ
- **เติมวันที่ขาดได้เอง:** ทุกรอบตรวจย้อนหลัง 45 วันตามปฏิทิน วันที่เคยพลาดจะถูกเติมให้
  API รับช่วงวันที่ได้ไม่เกิน 31 วันต่อครั้ง จึงเรียก 2 ครั้งต่อรอบ
- **ปลอดภัยเมื่อข้อมูลเสีย:** ถ้ามีค่าที่ผิดปกติหรือเสียหาย ทั้งรอบจะล้ม ไม่มีการบันทึกข้อมูลแค่บางส่วน
- **ตรวจสอบย้อนหลังได้:** ทุกรอบที่รัน ทั้งสำเร็จและล้มเหลว ถูกบันทึกใน `ingestion_log`

## เริ่มต้นใช้งาน

ต้องมี [uv](https://docs.astral.sh/uv/) ถ้าเครื่องยังไม่มี Python 3.12 uv จะติดตั้งให้เอง

```bash
uv sync                      # 1. ติดตั้ง
cp .env.example .env         # 2. แล้วใส่ API key ใน .env  (PowerShell: Copy-Item .env.example .env)
uv run bot-api-daily         # 3. รัน
```

ผลลัพธ์จริง (รอบแรก แล้วรันซ้ำซึ่งถูกต้องที่ไม่เพิ่มอะไร):

```
OK: 30 fetched, 20 kept, 20 new rows saved (newest: 2026-12-11)
OK: 30 fetched, 20 kept, 0 new rows saved (newest: 2026-12-11)
```

### ขอ API key

1. สมัครที่ <https://portal.api.bot.or.th>
2. สมัครใช้ผลิตภัณฑ์ **Exchange Rates** (กด "Access with this plan") แล้วสร้าง app
   จากตะกร้าและส่งคำขอ
3. เมื่อได้รับอนุมัติ ไปที่ Profile → My apps แล้วคัดลอกช่อง **Token** (ไม่ใช่ Token Hash)
4. ใส่ใน `.env` เป็น `BOT_API_KEY=...` ไฟล์ `.env` ถูก git ignore ไว้แล้ว ห้าม commit

token ไม่มีวันหมดอายุ ถ้าหลุดให้กด **Rotate credentials** ที่ portal
ถ้าเห็น `HTTP 403: Access to this API has been disallowed` แปลว่า token ผิดหรือยังไม่ได้รับอนุมัติ

## การตั้งค่า

| ตัวแปร         | จำเป็น | ค่าเริ่มต้น                                  | ความหมาย                  |
|---------------|--------|-------------------------------------------|---------------------------|
| `BOT_API_KEY` | ใช่     |                                           | API key ของ ธปท.          |
| `BOT_DB_PATH` | ไม่     | `.venv/bot_api_daily_AmonsakSukchaem.db`  | ตำแหน่งไฟล์ฐานข้อมูล SQLite |

ค่าทั้งหมดอ่านจาก environment และโหลดจากไฟล์ `.env` ในเครื่องด้วย ถ้ามีทั้งสองที่
environment จริงจะชนะ `.env` ทำให้ scheduler หรือ CI ส่ง key เข้ามาได้โดยไม่ต้องมีไฟล์

> **ข้อควรระวัง:** ค่าเริ่มต้นเก็บฐานข้อมูลไว้ใน `.venv/` ตามที่โจทย์กำหนด
> ถ้าลบหรือสร้าง `.venv` ใหม่ ข้อมูลจะหายไปด้วย ตั้ง `BOT_DB_PATH` เพื่อเก็บไว้ที่อื่น

## ข้อมูลที่บันทึก

```mermaid
erDiagram
  ingestion_log ||..o{ usd_thb_daily : "inserted by (run_at = fetched_at)"
  ingestion_log {
    INTEGER run_id PK "AUTOINCREMENT"
    TEXT run_at "NOT NULL, UTC"
    TEXT window_start "Bangkok date"
    TEXT window_end "Bangkok date"
    INTEGER rows_fetched
    INTEGER rows_inserted
    TEXT status "success | failed"
    TEXT error "null on success"
  }
  usd_thb_daily {
    TEXT period PK "YYYY-MM-DD, Bangkok business day"
    REAL thb_per_usd "NOT NULL, > 0, THB per 1 USD"
    TEXT fetched_at "NOT NULL, UTC"
  }
```

- `usd_thb_daily` เก็บวันทำการละหนึ่งแถว `period` เป็น primary key วันเดียวกันจึงถูกบันทึกซ้ำไม่ได้
- `ingestion_log` เก็บรอบการรันละหนึ่งแถว ทั้งรอบที่สำเร็จและรอบที่ล้ม
- เส้นประคือความสัมพันธ์**เชิงตรรกะ** ไม่ใช่ foreign key แต่ละรอบประทับเวลา UTC เดียวกันลงใน
  `fetched_at` และ `run_at` จึงรู้ได้ว่ารอบไหนบันทึกแถวไหน หนึ่งรอบบันทึกได้ศูนย์แถวหรือมากกว่า
  (ศูนย์เมื่อรันซ้ำหรือรอบนั้นล้ม) และแต่ละแถวมาจากรอบเดียวเท่านั้น

เปิดไฟล์ด้วยโปรแกรม SQLite ทั่วไป (เช่น DB Browser for SQLite หรือ `sqlite3` CLI):

```sql
SELECT period, thb_per_usd FROM usd_thb_daily ORDER BY period DESC LIMIT 20;
SELECT run_at, status, rows_inserted, error FROM ingestion_log ORDER BY run_id DESC LIMIT 5;

-- แต่ละแถวถูกบันทึกโดยรอบไหน
SELECT d.period, d.thb_per_usd, l.run_id
FROM usd_thb_daily d JOIN ingestion_log l ON l.run_at = d.fetched_at
ORDER BY d.period DESC;
```

## ถามคำถามจากข้อมูล

`bot-api-report` สรุปข้อมูลที่บันทึกไว้เป็น JSON โดยเปิดฐานข้อมูลแบบอ่านอย่างเดียว
จึงเปลี่ยนแปลงข้อมูลไม่ได้เลย:

```bash
uv run bot-api-report               # ค่าล่าสุด, การเปลี่ยนแปลงรายวันและ 20 วัน, ต่ำสุด/สูงสุด, ความสดของข้อมูล
uv run bot-api-report --spot 4000   # เพิ่มผลต่อราคาทองไทยที่ราคา spot นี้
```

```json
"window_change": { "from": "2026-11-12", "to": "2026-12-11", "thb": 0.238, "pct": 0.7, "baht": "weakened" },
"gold": { "thb_change_per_0_10_fx_move": 189, "thb_change_from_window_fx_move": 450 }
```

ราคา spot 4000 เป็นค่าสมมติ ตัวเลขราคาทองเป็นการประมาณจาก `spot × USD/THB × 0.473`
ยังไม่รวมค่าพรีเมียมและส่วนต่างราคาซื้อขาย

ใน Claude Code มี project skill [`usd-thb-insights`](.claude/skills/usd-thb-insights/SKILL.md)
ที่ตอบคำถามภาษาธรรมดาได้ เช่น "เดือนนี้บาทอ่อนไหม และถ้าทองอยู่ที่ 4,000 ดอลลาร์จะกระทบราคาทองแค่ไหน"
skill นี้รัน report ตรวจว่าข้อมูลยังสด แล้วยกตัวเลขจาก report มาตอบ ไม่คำนวณเลขเอง

## Exit code

| รหัส | ความหมาย                                                       |
|------|----------------------------------------------------------------|
| 0    | สำเร็จ                                                          |
| 1    | รอบนี้ล้ม (API, ข้อมูล หรือฐานข้อมูล) และบันทึกไว้ใน `ingestion_log` ยกเว้นกรณีฐานข้อมูลใช้ไม่ได้เอง (เช่น ถูกล็อก) ซึ่งสาเหตุจะแสดงทาง stderr เท่านั้น |
| 2    | ตั้งค่าไม่ถูกต้อง เช่น ไม่มี API key จึงไม่ได้เริ่มทำงาน              |

log ออกทาง stderr ส่วนบรรทัดสรุปผลออกทาง stdout

## ตั้งให้รันทุกวัน

ตั้งให้ `uv run bot-api-daily` รันวันละครั้ง (cron หรือ Windows Task Scheduler) จากโฟลเดอร์
project เวลาที่ตั้งไม่ต้องแม่นยำ ถ้าอัตราของวันนี้ยังไม่ประกาศ รอบถัดไปจะดึงมาให้เอง

## สำหรับนักพัฒนา

```bash
uv run pytest            # test (ไม่ใช้เครือข่าย ไม่ต้องมี API key)
uv run ruff check .      # lint
uv run ruff format .     # จัดรูปแบบโค้ด
```

CI รัน lint, ตรวจรูปแบบโค้ด และ test บน Ubuntu และ Windows ทุกครั้งที่ push และเปิด pull request

```
src/bot_api_daily/
  config.py     ค่าตั้งต้นและข้อตัดสินใจเรื่องข้อมูล (20 จุด, ย้อนหลัง 45 วัน, ช่วง 20-50)
  client.py     Extract: ไฟล์เดียวที่รู้จัก BOT API
  transform.py  Transform: ตรวจความถูกต้องและเลือก 20 จุดล่าสุด (pure functions)
  storage.py    Load: schema ของ SQLite, insert ที่รันซ้ำได้, บันทึกการรัน
  models.py     DailyRate ที่ Transform และ Load ใช้ร่วมกัน
  cli.py        ต่อทุกขั้นเข้าด้วยกัน, exit code
  report.py     สรุปข้อมูลที่บันทึกไว้แบบอ่านอย่างเดียว (bot-api-report)
tests/          test หนึ่งไฟล์ต่อหนึ่งโมดูล
```

## อ่านเพิ่มเติม

- [`NOTES.md`](NOTES.md): โจทย์นี้มีไว้ทำอะไร จุดที่ไม่ชัด และเหตุผลของการตัดสินใจ
- [คู่มือการใช้งานออนไลน์](https://amon1911.github.io/bot-api-daily/user_guide.html) ไฟล์ต้นฉบับอยู่ที่
  [`docs/user_guide.html`](docs/user_guide.html)
- [`AGENTS.md`](AGENTS.md) / [`CLAUDE.md`](CLAUDE.md): คำสั่งสำหรับ AI coding agent ที่ทำงานใน repo นี้

แหล่งข้อมูล: [BOT API Portal ของธนาคารแห่งประเทศไทย](https://portal.api.bot.or.th)
