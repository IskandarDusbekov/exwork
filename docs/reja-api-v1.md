# API v1 — reja

Maqsad: saytning yadrosiga (narxlash, qidiruv, hisob) tashqi mijozlar xavfsiz ulana olsin —
avval **Excel add-in** (Excel-DNA), keyin Telegram bot, kerak bo'lsa desktop va hamkorlar.
Narxlash mantig'i va narx bazasi **faqat serverda** qoladi: mijoz faylni yuboradi va natijani oladi.

Birinchi o'rinda xavfsizlik: API sukut bo'yicha **o'chiq**, har bir qadam tokenga, limitga va jurnalga bog'langan.

## 1. Asosiy qarorlar

| Savol | Qaror | Nega |
|---|---|---|
| Kutubxona | Oddiy Django (`api` ilovasi), DRF yo'q | Yangi bog'liqlik va hujum yuzasi yo'q; sayt servislari to'g'ridan-to'g'ri chaqiriladi |
| Manzil | `/api/v1/…` | Versiya manzilda — eski mijozlar buzilmaydi |
| Format | JSON (fayl yuklash — `multipart/form-data`, natija — fayl) | |
| Kirish | `Authorization: Bearer mh_…` token | Cookie/sessiya API'da **ishlamaydi** → CSRF hujumi yo'q |
| Yoqish | Panel → Созламалар → «API» kaliti, sukut — o'chiq | Tayyor bo'lmaguncha hech kim ulana olmaydi |

## 2. Xavfsizlik (1-o'rin)

### Tokenlar
- Ko'rinishi: `mh_<8 belgili prefiks>_<32 belgili sir>` (`secrets.token_urlsafe`). Prefiks — qaysi token ekanini
  jurnalda ko'rsatish uchun (sir emas).
- Bazada **faqat SHA-256 xeshi** saqlanadi. Token bir marta — yaratilganda — ko'rsatiladi; yo'qolsa, yangisi yaratiladi.
  Baza o'g'irlansa ham tokenlar ishlamaydi.
- Tekshirish vaqti doimiy (`hmac.compare_digest`), noto'g'ri token ham, yo'q token ham bir xil javob: `401`.
- Har tokenda: nomi («Excel — ish kompyuteri»), huquqlari (`scopes`), muddati (sukut 1 yil), oxirgi ishlatilgan
  vaqt va IP, bekor qilingan vaqt.
- Bir kishiga ko'pi bilan **10 ta** faol token.
- **Xodim va admin hisoblariga token berilmaydi** (`is_staff`): panel 2FA bilan himoyalangan, API uni chetlab o'tmasin.
- Hisob faolsizlantirilsa (`is_active=False`) yoki paroli tiklansa — barcha tokenlari ishlamay qoladi.

### Huquqlar (scopes)
- `read` — hisob, balans, ishlar ro'yxati, holat, qidiruv.
- `price` — fayl yuklash, narxlashni boshlash, natijani yuklab olish (pul sarflaydi).
- Endpoint kerakli huquq bo'lmasa — `403 insufficient_scope`.

### Limitlar va hujumdan himoya
- Har tokenga: daqiqasiga 60 so'rov (o'qish), soatiga 30 ta yuklash. Oshsa — `429` va `Retry-After`.
- Har IP'ga: noto'g'ri token bilan 15 daqiqada 20 urinish → IP avtomatik bloklanadi (saytdagi «Блокланган IP'лар» bilan bir).
- Fayl hajmi, soni, arxiv cheklovlari — saytdagi bilan **bir xil** (`panel.conf`: `max_upload_mb`, `max_files`, …);
  kvota va tarif tekshiruvi (`check_quota`, `billing.lock.upload_block`) ham o'sha.
- Har bir obyekt faqat **egasiga** ko'rinadi: boshqaning UUID'si — `404` (bor-yo'qligi ham bilinmaydi).
- Xato javoblarida stack trace, fayl yo'li, SQL yo'q — faqat `{"error": {"code", "message"}}`.
- Faqat HTTPS (production'da `SECURE_SSL_REDIRECT`); javoblarda `Cache-Control: no-store`.

### Jurnal
- Token yaratildi / bekor qilindi — `Event` (`api_token`), kim va qaysi IP'dan.
- Har so'rov saytdagi «Кириш уринишлари» jurnaliga token egasi nomidan tushadi (manzil `/api/v1/…`); token prefiksi —
  «Фойдаланувчи йўли»da (`api:<prefix>`). Alohida `api` turi — 5-bosqichda.
- Panelda: kimda nechta token, oxirgi ishlatilishi, admin istalgan tokenni bekor qila oladi.

## 3. Endpointlar

### 1-bosqich — poydevor (hozir)
| Usul | Manzil | Huquq | Nima qiladi |
|---|---|---|---|
| GET | `/api/v1/me` | `read` | Kim ekanim: ism, email, tarif, balans, token nomi va huquqlari |
| GET | `/api/v1/ping` | — | Server ishlayaptimi, API versiyasi (token shart emas) |

### 2-bosqich — narxlash
| Usul | Manzil | Huquq | Nima qiladi |
|---|---|---|---|
| POST | `/api/v1/batches` | `price` | Excel fayllarni yuklash (saytdagi «Файл танлаш» bilan bir xil) → `id`, topilgan lokal/RES |
| GET | `/api/v1/batches/{id}` | `read` | Listlar, juftliklar, holat |
| POST | `/api/v1/batches/{id}/start` | `price` | Narxlashni boshlash (manba: `res` / `base` + viloyat, yil) |
| GET | `/api/v1/batches/{id}/progress` | `read` | Foiz, bosqich, tayyor smetalar |
| GET | `/api/v1/jobs/{id}/download` | `read` | Tayyor Excel (tarif bo'yicha ochiq qatorlar — saytdagi kabi) |
| GET | `/api/v1/works` | `read` | Oxirgi ishlar ro'yxati |

### 3-bosqich — qidiruv (Excel yon paneli va `=MHNARX()`)
| Usul | Manzil | Huquq | Nima qiladi |
|---|---|---|---|
| GET | `/api/v1/rassenka?q=` | `read` | Расценка qidiruvi |
| GET | `/api/v1/prices?q=&region=&year=` | `read` | Resurs narxi bazadan |

### 4-bosqich — Excel add-in'ni bog'lash
- Add-in parol so'ramaydi. Saytda «Excel'ни улаш» → 6 xonali kod (10 daqiqa, bir marta) → add-in kodni yuboradi
  → `read`+`price` huquqli token oladi. Telegram bog'lashdagi kabi.

## 4. Javob formati

```json
// muvaffaqiyat
{"ok": true, "data": {...}}
// xato
{"ok": false, "error": {"code": "invalid_token", "message": "Token нотўғри ёки муддати ўтган."}}
```
Xato kodlari: `api_disabled` (503), `invalid_token` (401), `insufficient_scope` (403), `not_found` (404),
`rate_limited` (429), `quota` / `billing` (402), `bad_request` (400).

## 5. Ish tartibi
1. Poydevor: `api` ilovasi, `ApiToken`, kirish dekoratori, limitlar, kalit, jurnal, sozlamalarda token boshqaruvi,
   `/me`, `/ping`, xavfsizlik testlari. **← qilindi (2026-12-21)**
2. Narxlash endpointlari (saytdagi servislar orqali, yangi mantiq yo'q).
3. Qidiruv endpointlari.
4. Bog'lash kodi va Excel-DNA add-in MVP.
5. Panel: tokenlar ro'yxati, API so'rovlari statistikasi.
