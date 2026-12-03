# Reja: ma'lumot markazi, shablonlar, xizmatlar bozori

Yozilgan: 2026-12-03. Holat: **1–4-bosqich kodi yozildi (commit qilinmagan). Prochie va bozor saytda yopiq (panel → Funksiyalar).**
Bu fayl yangi sessiyada (boshqa akkauntda) ishni davom ettirish uchun yozilgan: avval shu faylni to'liq o'qing.

---

## 1. Maqsad

1. Oyiga kamida **1 mln so'm** tushum: server va boshqa xarajatlarni qoplash.
2. Saytga 5 xil auditoriyani jamlash: **smetachi, PTO, texnazor, quruvchi/firma, buxgalter**.
3. Odam qurilishga oid nima izlasa (rassenka, narx, prochie, AKT shabloni, ShNK), javobni bizdan topsin, boshqa joyga ketmasin va qiyinchilikka uchrasa bizni eslasin.

**Asosiy qoida:** javob bepul, ish pullik.
- Savolning javobi ochiq (Google ham ko'radi).
- Yuklab olish va saqlash ro'yxatdan o'tganlarga.
- Mashina bajargan ish (smeta narxlash, Ф-2/Ф-3) pullik.

**Muhim:** asosiy mantiq, ya'ni **Narxlash va Texnazor**, yo'qolmasligi kerak. Bosh sahifada ular birinchi turadi, ma'lumot ikkinchi.

---

## 2. Nega bu yo'l (tahlil qisqacha)

| Manba | Fakt |
|---|---|
| stat.uz (01.05.2026) | qurilish tashkilotlari 31 489 ta |
| Telegram «smetaishi» (3 095 a'zo) va «ҚУРИЛИШ МУХАНДИСЛАРИ» (2 458) | eng ko'p savollar: rassenka 762, prochie 551, katalog 512, Ф-2 299, AKT skrytyx 242, NDS 135 |
| Google takliflari (UZ) | «прочие затраты подрядчика узбекистан / 17 27», «акт скрытых работ узбекистан шнк / образец word / excel», «расценки на строительные работы в ташкенте», «шнк 3.01.01-22», «smeta kurslari», «smeta ai uz», «технадзор ташкент», «qurilish materiallari narxlari», «работа сметчиком в ташкенте» |
| hh.uz | butun UZ: «сметчик» 14 vakansiya (6–20 mln), ПТО 49, прораб 76 |
| OLX | «смета» 954 e'lon, deyarli hammasi ta'mir; mutaxassis xizmatlari Telegram'da yashaydi |
| TGStat | smeta kanallari juda kichik (≤700 obunachi), kuchli kanal yo'q |
| Raqiblar | PTO-UZ (Ф-2 2 000 so'm, ofyorta 3 000), Construct 2.0, M29 MAO: hammasi dastur, ma'lumot markazi yo'q |

Xulosa: talab ma'lumotga (rassenka, prochie, shablon, narx). Pul vositalardan keladi (narxlash, Texnazor). Guruh chatida «qilib beraman» e'lonlari ko'rinmay qoladi, shuning uchun bizda xizmatlar bozori kerak, lekin u o'zi pul topadigan biznes emas, odamlarni saytda ushlab turadi.

---

## 3. Hozir bor narsalar (kod xaritasi)

| Narsa | Qayerda |
|---|---|
| Bosh sahifa | `jobs/views.py`: `index` (kirmaganga → `landing`, ~125-qator), `landing` (~846-qator); shablonlar `jobs/templates/jobs/landing.html`, `index.html` |
| Rassenka ochiq sahifasi | `/rassenka/`, `/rassenka/<shifr>/`: `jobs/views_rassenka.py`, app `rassenka/` (sayt ko'rinishi `rassenka.models.Config`) |
| Katalog ochiq sahifasi | `/katalog/`: `jobs/views_katalog.py`, app `katalog/` |
| Sitemap, SEO | `web/urls.py` → `sitemap.xml`; `panel/seo.py`, `panel/views_seo.py` |
| Excel ko'rinishi (xlview) | `jobs/preview.py`, `billing/lock.py` |
| Fayl brendi (metadata) | `core/brand.py` |
| Billing (balans, tarif, Click, qulf) | app `billing/`; qo'llanma `docs/tolov-tizimi.md` |
| Telegram bot | app `tgbot/` |
| Panel menyusi | `panel/templates/panel/menu.html`, `base.html` |
| URL ulanishi | `web/urls.py` (include), `jobs/urls.py` |
| Testlar | faqat `pytest` |

**Diqqat:** 2026-12-03 holatida commit qilinmagan o'zgarishlar bor (`katalog/suggest.py`, `katalog/tests_suggest.py`, `jobs/bulk_price.py` va boshqalar: katalog narx taklifi, faqat admin). Yangi ishni boshlashdan oldin `git status` ni ko'ring va egasidan so'rang.

---

## 4. Bajarish tartibi

| # | Bosqich | Kim | Tayyor degani |
|---|---|---|---|
| **0** | Billingni serverda yoqish | foydalanuvchi (server) | haqiqiy 1 000 so'm to'lov o'tdi |
| **1** | **Shablonlar kutubxonasi** ← BIRINCHI KOD ISHI | Claude | panelda yuklash ishlaydi, `/shablonlar/` ochiq, testlar o'tadi |
| **2** | Bosh sahifani qayta tuzish | Claude | vositalar yuqorida, qidiruv va 4 ta ma'lumot kartochkasi |
| **3** | Prochie sahifasi | ✅ qurildi (PKM 583) | qoidalar + kalkulyator + 2-ilova moddalari |
| **4** | Xizmatlar bozori | ✅ kod yozildi, yopiq; 20 ta kartochka yig'ilgach ochiladi | e'lon berish, tasdiqlash, profil belgisi |
| **5** | O'sish: kanal, taklif bonusi, kurslar | doimiy | haftalik ro'yxatdan o'tish o'sib boradi |
| **6** | Buxgalter va firmalar (Ф-2 → NDS jamlanmasi, tender) | keyin | |

### 0-bosqich: billingni yoqish (server, kod emas)
1. `/srv/narxlash/.env` ga Click kalitlari: `CLICK_SERVICE_ID`, `CLICK_MERCHANT_ID`, `CLICK_SECRET_KEY`, `CLICK_MERCHANT_USER_ID`.
2. `manage.py billing_check --site --ping`.
3. Haqiqiy 1 000 so'mlik to'lov bilan sinash.
4. Fiskal chek (IKPU/OFD) haqida Click'dan so'rash: qilinmagan.
5. Panelda `billing_on` ni yoqish va tariflarni kiritish.

Batafsil: `docs/tolov-tizimi.md`, `deploy/README.md` («10. To'lov tizimi»).

---

## 5. 1-bosqich: «Shablonlar» kutubxonasi (texnik topshiriq)

Bu bozor emas, **kutubxona**: faqat admin to'ldiradi. Ko'rinishi bozorga o'xshaydi (kartochkalar, filtr, qidiruv).

### 5.1. Model (yangi app, masalan `shablon`)
| Maydon | Izoh |
|---|---|
| `title` | nomi, masalan «Yashirin ishlar dalolatnomasi (AKT skrytyx rabot)» |
| `slug` | URL uchun, noyob |
| `description` | tavsif: nima uchun, qachon, qaysi ShNK asosida (matn, Google o'qiydi) |
| `category` | AKT va dalolatnomalar · Ф-2/Ф-3 · М-29 · ijro hujjatlari · smeta namunalari · buxgalteriya (ro'yxat panelda tahrirlanadi, kodda qotirilmaydi) |
| `audience` | bir nechta: smetachi / PTO / texnazor / quruvchi / buxgalter |
| `access` | `all` (hammaga) · `user` (ro'yxatdan o'tganlarga) · keyinroq `paid` |
| `status` | `draft` / `published` |
| fayllar | bitta shablonda bir nechta fayl (Word/Excel/PDF), har birida versiya; yangi versiya eskisini o'chirmaydi (arxiv) |
| statistika | ko'rishlar, yuklab olishlar (kunlik) |
| `created/updated`, kim yuklagan | |

### 5.2. Admin panel → «Shablonlar»
- Ro'yxat: qidiruv va filtr (toifa, holat, kirish).
- Yaratish/tahrirlash: maydonlar, fayl yuklash (drag-drop), yangi versiya, arxiv.
- Chop etish/qoralama, o'chirish (2 bosqichli tasdiq, mavjud `_confirm2` uslubida).
- Statistika: eng ko'p ko'rilgan va yuklab olingan shablonlar.
- Menyuga qo'shish: `panel/templates/panel/menu.html`.

### 5.3. Saytda
- `/shablonlar/`: kartochkalar; toifa va auditoriya filtri; qidiruv.
- `/shablonlar/<slug>/`:
  - nomi, tavsifi va **ko'rinish hammaga ochiq**: Excel uchun mavjud xlview, Word/PDF uchun birinchi sahifa yoki matn;
  - yuklab olish tugmasi `access` bo'yicha; yopiq bo'lsa «Bepul ro'yxatdan o'ting» va kirgandan keyin shu sahifaga qaytish;
  - ostida **ko'prik** vositaga, masalan: «Ф-2/Ф-3 ni qo'lda yozmang → Texnazor».
- Sahifalar `sitemap.xml` ga o'zi qo'shiladi (`panel/seo.py`).
- 3 til (i18n): kirill asosiy, lotin, rus; mavjud i18n qoidasi bo'yicha.

### 5.4. Xavfsizlik
- Faqat admin yuklaydi.
- Ruxsat etilgan turlar: `.docx .xlsx .pdf` (kerak bo'lsa `.doc .xls`). **Makrosli fayllar (`.xlsm .docm`) taqiqlanadi.**
- Hajm chegarasi (panelda sozlanadi).
- Fayl `media` ichida, ochiq URL emas: yuklab olish view orqali, ruxsat tekshiriladi.
- Yuklab olishda brend metama'lumoti yoziladi (`core/brand.py` qoidasi), jadval ichiga yozilmaydi.

### 5.5. Testlar (pytest)
- `access=user` bo'lsa, kirmagan yuklay olmaydi (redirect yoki 403), kirgan yuklaydi.
- `draft` sahifasi ochiq emas (404).
- Makrosli fayl rad etiladi.
- Sitemap'da faqat `published` shablonlar.
- Yuklab olish hisoblagichi oshadi.

### 5.5a. Qilingani (2026-12-03)
- App `shablon/` (modellar, `services.py`: tekshirish, versiya, brend, ko'rinish, statistika), migratsiya `0001`.
- Sayt: `jobs/views_shablon.py`, `jobs/templates/jobs/shablon_list.html`, `shablon_detail.html`, `_shablon_css.html`; URL `/shablonlar/`, `/shablonlar/<slug>/`, `/shablonlar/<slug>/f/<id>/`.
- Menyudagi «Шаблонлар» havolasi faqat chop etilgan shablon bo'lsa chiqadi (`shablon_tags.shablon_open`).
- Panel: `panel/views_shablon.py`, `panel/templates/panel/shablon_*.html`; chap menyuda «Шаблонлар»; hajm chegarasi — «Созламалар» → «Шаблонлар».
- Sitemap: `panel/views_seo.public_pages`. Ruscha tarjimalar qo'shildi. Testlar: `shablon/tests.py`.
- Qolgani: PDF ko'rinishi (kutubxona yo'q — faqat fayl kartochkasi), eski .doc/.xls ko'rinishi yo'q; kontentni (AKT matnlari) foydalanuvchi to'ldiradi.

### 5.6. Tayyor degani
Admin panelda shablon yuklaydi, tavsif yozadi, kirishni belgilaydi → sayt `/shablonlar/` da ko'rinadi → qoida bo'yicha yuklanadi → testlar o'tadi.

**Kontent:** AKT shablonlari va ShNK izohlarini foydalanuvchi yoki tanish PTO mutaxassisi tekshiradi. Claude shablon matnini «to'g'ri» deb kafolatlamaydi.

---

## 6. 2-bosqich: bosh sahifa

```
┌─────────────────────────────────────────────┐
│  Smetani 5 daqiqada narxlang                │  ← asosiy taklif
│  [ Smeta yuklash ]   [ Texnazor: Ф-2/Ф-3 ]  │
├─────────────────────────────────────────────┤
│  🔍 Rassenka, narx, prochie, shablon...     │  ← bitta qidiruv, hamma bazadan
├─────────────────────────────────────────────┤
│ Rassenka │ Narxlar │ Prochie │ Shablonlar │ Xizmatlar │
├─────────────────────────────────────────────┤
│  Eng ko'p so'ralganlar · Yangiliklar (PKM)  │
└─────────────────────────────────────────────┘
```
- Menyu: **Narxlash · Texnazor** · Ma'lumot ▾ (Rassenka, Narxlar, Prochie, Shablonlar, ShNK) · Xizmatlar · Blog.
- 5 auditoriya eshigi: «Men smetachiman», «Men PTOman»...; har biri o'zining 5 ta kerakli narsasini ko'rsatadi.
- Kirgan foydalanuvchiga hozirgidek o'z ishlari (`jobs/index.html`).
- Google'dan odam asosan ichki sahifalarga tushadi. Shuning uchun **har ma'lumot sahifasi ostida ko'prik** bo'ladi:

| Sahifa | Ko'prik |
|---|---|
| Rassenka | «Smetangizdagi hamma rassenkalarni narxlang → Narxlash» |
| Narxlar/katalog | «Smetangizni zavod narxlari bilan solishtiring → Narxlash» |
| Prochie | «Svodka avtomatik hisoblanadi → Narxlash» |
| Shablonlar, Ф-2 | «Ф-2/Ф-3 ni qo'lda yozmang → Texnazor» |
| Xizmatlar | «Smetachilar bizda tezroq ishlaydi → Narxlash» |

Ko'prik javobni yopmaydi: avval javob to'liq ko'rinadi, ko'prik ostida turadi.

---

### 6a. Qilingani (2026-12-03)
- Menyu (`jobs/templates/jobs/_site_header.html`): **Нархлаш · Техназор · Маълумот ▾ · Қўлланма ▾ · Тизим ҳақида ▾**; telefonda guruh sarlavhalari bilan.
- Umumiy qidiruv `/qidiruv/` (`jobs/views_search.py`, `qidiruv.html`): rassenka, katalog, shablonlar bir sahifada; noindex.
- Bosh sahifa: hero tugmalari «Смета юклаш» + «Техназор: Ф-2/Ф-3»; ostida `_hub.html` — qidiruv, 4 kartochka (Prochie «tez orada»), 5 auditoriya eshigi; sonlar `jobs/templatetags/hub.py` (kesh 5 daq).
- Ko'priklar: `_bridge.html` rassenka ro'yxati, rassenka shifr sahifasi, katalog ostida; shablonlarda o'zi bor.
- Testlar: `jobs/tests_hub.py`. Qolgani: «Eng ko'p so'ralganlar · Yangiliklar (PKM)» bloki va Xizmatlar menyusi — 3–4-bosqichlardan keyin.

## 7. 3-bosqich: prochie
- PKM № 583 (21.10.2026) **rasmiy matni va ilovalari** lex.uz dan olinadi. Foizlar taxmin qilinmaydi.
- Panel jadvali: viloyat × obyekt turi → foiz, hujjat, sana; eski qiymatlar arxivda.
- Sahifa `/prochie/`, botda «prochie Samarqand».
- Hisob formulasi kodda bor: `core/svodka.py`. Prochie = (to'g'ridan-to'g'ri xarajatlar − uskuna) × foiz; sug'urta 0,32%; NDS 12%.
- Smeta narxlashda viloyat bo'yicha foiz avtomatik taklif qilinadi.

### 7a. Qilingani (2026-12-03)
- PKM 583 matnida **viloyat jadvali yo'q** (reja taxmini noto'g'ri edi): 2027-01-01 dan byudjet va davlat ulushi ≥50% obyektlarda prochie 20% + foyda 7% = 27% (См+Сзп+Сэм dan); yangi tashkilot (≤1 yil) 10% + 7%; tendersiz to'g'ridan-to'g'ri shartnoma — «Шаффоф қурилиш» α + 7%; ishlab chiqarish bilan bog'liq prochie 2,5% (tog'li/cho'l/borish qiyin — 5%); 1 kishi-soat = EKIH ning 5%. 2-ilova: 20% ning 11 moddasi.
- `prochie` app: `Norm` (bitta yozuv = bitta hujjat tahriri, tarix o'chmaydi), `current()` — kuchdagi eng oxirgisi, bo'lmasa eng yaqin kelajakdagisi. `0002_pkm583` — seed (rus matnidan; UZ PDF o'qilmadi, sarlavha o'zimizning tarjima).
- Sayt `/prochie/` (`jobs/views_prochie.py`, `prochie.html`): foizlar, «… dan kuchga kiradi», qo'llanish doirasi, formula, JS kalkulyator (serverga hech narsa yubormaydi), 2-ilova jadvali, qoidalar, manba, ko'prik «Narxlash». Menyuda «Прочие» ochiq; hub kartochkasi faol («20% + 7%»); sitemap.
- Panel «Прочие затраты» (`panel/views_prochie.py`): ro'yxat, yangi tahrir (oldingisidan nusxa), tahrirlash — faqat superuser, audit; moddalar «Nomi | foiz» qatorlari, yig'indi prochie ga teng bo'lmasa ogohlantiradi.
- Hal qilinmagan: `core/svodka.py` dagi standart prochie 19% — 2027 byudjet obyektlari uchun 20%+7% ga o'tkazish egasining qarori; botda «prochie» so'rovi va narxlashda avtomatik taklif — keyin. Hujjat matni (sarlavha, moddalar) RU/lotin sahifada ham kirillda qoladi.

## 8. 4-bosqich: xizmatlar bozori
- Ikki tur: **«Qilib beraman»** va **«Kerak»**. Ish so'rash (rezyume) yo'q.
- Toifalar: smeta tuzish · Ф-2/Ф-3/М-29 · AKT va ijro hujjatlari · hajm hisobi (vedomost) · ekspertiza/tekshiruv · texnazor · qurilish buxgalteriyasi.
- Kartochka: viloyat, narx, muddat, **«sayt orqali N ta ish» belgisi** (tizim biladi: narxlangan smetalar, Texnazor obyektlari).
- Kontakt faqat ro'yxatdan o'tganlarga. Admin tasdiqlaydi. Muddati tugasa e'lon o'zi yopiladi.
- E'lon sayt va bot orqali beriladi. Bot guruhga o'zi yozmaydi: tayyor matnni beradi, foydalanuvchi o'zi tashlaydi.
- **Pulni orada ushlamaymiz** (escrow/komissiya yo'q). Keyinroq pullik e'lon ko'tarish (3–5 ming) va vakansiya (20–50 ming), billing balansidan.
- Boshlash: guruhlarda «qilib beraman» deganlarga foydalanuvchi shaxsan yozadi. Kamida **20 ta kartochka** tayyor bo'lmaguncha bozor ochilmaydi.


### 8a. Qilingani (2026-12-03)
- `bozor` app: `Listing` (offer/need, 7 toifa, viloyat + masofadan, narx va muddat erkin matn, telefon/Telegram, holat pending/approved/rejected/closed, `expires` = tasdiqdan 30 kun, ko'rish va kontakt hisobi). Admin egasiz e'lon qo'sha oladi (`author_name`).
- Sayt `/xizmatlar/` (`jobs/views_bozor.py`): ro'yxat (tur tablari, toifa chiplari, viloyat, qidiruv), e'lon sahifasi (kontakt faqat kirganlarga, «pulni orada ushlamaymiz» ogohlantirishi, «sayt orqali N ta ish» belgisi), e'lon berish/o'zgartirish (har o'zgarish qayta tekshiruvga), «Менинг эълонларим» (rad sababi, yopish, tugashiga 5 kun qolganda uzaytirish), egasiga Telegram guruh uchun tayyor matn. Cheklov: bir vaqtda 5 ta e'lon, kuniga 10 ta yangi; matnda havola taqiqlangan.
- Panel «Хизматлар бозори»: tablar (tekshirishda/saytda/muddati tugagan/rad/yopilgan), «N / 20 kartochka» progress, tasdiqlash, rad (sabab shart), yopish, o'chirish (ikki bosqich), admin nomidan qo'shish (darhol tasdiqlanadi).
- Kalitlar: `bozor_open` va `prochie_open` (panel → Funksiyalar), ikkalasi boshida yopiq: menyu, bosh sahifa, sitemap'da yo'q, oddiy foydalanuvchiga 404, admin ko'radi.
- Ko'tarish (ro'yxat boshiga) hozircha **bepul**: egasi `bozor_bump_days` (standart 3) kunda bir marta, admin istalgan payt; uzaytirilgan e'lon ham boshiga chiqadi. Tartib `Listing.raised` bo'yicha — pullik ko'tarish keyin shu maydonga ulanadi.
- Keyin: botdan e'lon berish, pullik ko'tarish (billing), yangi e'lon haqida adminga xabar.

---

## 9. Huquqiy chegara
- 🟢 **Ochiq:** smetalardan yig'ilgan rassenkalar; PKM'dagi prochie (manbasi bilan); o'zimiz yozgan shablonlar; ShNK (lex.uz yoki vazirlikka havola va bizning izoh); kalkulyatorlar.
- 🟡 **Ehtiyot:** katalog guruhda sotiladi. Qidiruv natijasi va o'rtacha narx ko'rsatiladi, faylning o'zi tarqatilmaydi; to'liq ro'yxat ro'yxatdan o'tganlarga.
- 🔴 **Hech qachon:** ABC kalit/aktivatsiya; birovning sotiladigan faylini tarqatish; guruhlardan telefon raqamlarini ko'chirish; soxta sharh/reyting; bot guruhga o'zi yozishi.

## 10. «Bizni eslasin» uchun
- Bot: guruh chatida `@bot расценка` (bor).
- Xabarnomalar: yangi PKM, yangi chorak katalogi, prochie o'zgarishi.
- Har Excel faylda brend (bor).
- Tez yordam: raqiblarning zaif joyi.
- O'z kanalimiz: haftalik «nima o'zgardi».

## 11. Ko'rsatkichlar
Haftalik ro'yxatdan o'tganlar, ulardan necha foizi pul to'laydi, oylik tushum.
Maqsad: oyiga 40–50 ta pullik harakat ≈ 1 mln so'm. Masalan: 25 smeta × ~24 000 + 3 tarif × 100 000 + 15 Texnazor obyekt-oy × 7 000.

---

## 12. Yangi sessiyaga birinchi xabar (nusxa olish uchun)

> `docs/reja-malumot-markazi.md` ni to'liq o'qi. 1-bosqich «Shablonlar kutubxonasi»ni 5-bo'limdagi topshiriq bo'yicha qur: avval `git status` ni ko'r va commit qilinmagan o'zgarishlar haqida mendan so'ra; mavjud app'lar uslubiga (rassenka, katalog, panel) moslab qur; testlar pytest bilan; tugagach nima qilinganini va nima qolganini ayt.
