# O'quv markaz boti

Telegram bot (aiogram 3): direktor / admin / o'qituvchi rollari. Ma'lumotlar bazasi: **Turso** (yoki lokal SQLite).

## Render sozlamalari
Mini App (davomat sahifasi va panel) ishlashi uchun **Web Service** kerak (Background Worker emas):
- Type: **Web Service** (pullik reja, bepul reja uxlab qoladi va bot to'xtaydi)
- Build: `pip install -r requirements.txt`
- Start: `python -m bot.main`
- Env: `BOT_TOKEN`, `DIRECTOR_IDS`, `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `PYTHON_VERSION=3.11.9`
- `PORT` va `RENDER_EXTERNAL_URL` ni Render o'zi beradi. Mini App manzili avtomatik olinadi
  (kerak bo'lsa `WEBAPP_URL=https://nom.onrender.com` deb qo'lda yozing).
- Health check path: `/`
- Background Worker sifatida ham ishlaydi, faqat Mini App tugmalari chiqmaydi (davomat chatda belgilanadi).

## Turso olish
```
turso db create markaz
turso db show markaz --url        # -> TURSO_DATABASE_URL
turso db tokens create markaz     # -> TURSO_AUTH_TOKEN
```
(Yoki turso.tech dashboard orqali.) Jadvallar bot birinchi ishga tushganda o'zi yaratiladi.
Turso o'rnatilmasa lokal `DB_PATH` (SQLite) ishlatiladi - Render'da deploydan keyin o'chib ketadi.

## Imkoniyatlar
- **Direktor**: o'qituvchi (foiz / o'quvchi boshiga: stavkaning 2 baravarigacha to'lagan o'quvchidan to'lovning 40%, undan ko'pidan stavka) va admin qo'shish, oyliklar, admin funksiyalari.
- **Admin**: guruh, o'quvchi qo'shish; to'lov kiritish va bekor qilish; o'quvchini ko'chirish; guruh/o'qituvchi/o'quvchini o'chirish; guruh o'qituvchisini almashtirish; qarzdorlar; oylik hisobot (o'tgan oylar ham).
- O'quvchining telefon raqami saqlanadi: qarzdorlar ro'yxati, davomat xabari va PDF'da ko'rinadi; "📞 Telefonni o'zgartirish" tugmasi bor.
- **To'lov kiritishda tavsiya etilgan summa**: o'quvchining sinfiga qarab (11-sinf: 600 000, 10-sinf: 550 000,
  9-sinf: 500 000, 8/7-sinf: 450 000, 6/5-sinf: 400 000 so'm) tavsiya ko'rsatiladi - "✅ ... so'm to'landi"
  tugmasini bossa, programma shu summa to'landi deb hisoblaydi. Agar summa boshqacha bo'lsa, "✏️ Boshqa summa
  kiritish" tugmasi orqali istalgan summa qo'lda kiritiladi. Boshqa sinflar uchun tavsiya ko'rsatilmaydi, to'g'ridan-to'g'ri summa so'raladi. Chat va Mini App'da ham ishlaydi.
- **O'qituvchi**: o'z guruhiga o'quvchi qo'shish, davomat (PDF adminga), oylik (o'tgan oylar ham), barcha guruhlari qarzdorlari. **To'lov kiritish huquqi yo'q** - faqat admin va direktor to'lov kirita oladi (Mini App'da ham, chatda ham); bu qoida ataylab shunday - o'qituvchi pul yig'ib, o'zi tizimga kiritib qo'yishiga yo'l qo'yilmaydi. **O'quvchini o'chirish huquqi ham yo'q** - xuddi shu sababda, faqat admin/direktor o'quvchini o'chira oladi (Mini App'da ham, chatda ham).
- **Oylik hisob-kitobi va hisobotlar doimiy saqlanadi**: agar o'quvchi biror oy uchun to'lov qilgandan keyin
  guruhdan chiqarilsa/o'chirilsa (masalan keyingi oy boshida), o'sha o'tgan oyning o'qituvchi oyligi
  **o'zgarmaydi** — "o'quvchi boshiga" turidagi oylik ham, Excel hisobotlar ham, shu jumladan, to'g'ridan-to'g'ri
  to'lovlar yozuvidan hisoblanadi, o'quvchi hozir ro'yxatda bor-yo'qligidan qat'i nazar. Xuddi shunday, agar
  **butun guruh** o'chirilsa va unda to'lov/davomat tarixi bo'lsa, guruh butunlay o'chirilmaydi, balki nomi
  o'zgartirilib (masalan "G1 (arxiv, 2026-12-05)") **arxivlanadi** — shunda o'tgan oylardagi o'qituvchi oyligi,
  reyestr hisobi va Excel hisobotlar to'liq saqlanadi, va asl nom (masalan "G1") bo'shab qoladi, keyinroq xuddi
  shu nomda yangi guruh ochish mumkin. Arxivlangan guruhlar kundalik ro'yxatlarda (guruhlar sahifasi, bugungi
  davomat, bildirishnomalar) ko'rinmaydi, faqat tarixiy hisob-kitoblarda inobatga olinadi. Hech qanday to'lov/
  davomat tarixi bo'lmagan bo'sh guruh oldingidek butunlay o'chiriladi.
- Oy oxirgi kuni (Toshkent vaqti bilan 09:00) admin va direktorga qarzdorlar ro'yxati avtomatik yuboriladi.
- To'lov summasi qanday bo'lishidan qat'i nazar, shu oy uchun o'quvchi qarzdor emas; yangi oyda qayta qarzdor.
- **Qidirish** (hamma): ism/familiya/telefon bo'yicha; o'qituvchi faqat o'z guruhlarida qidiradi.
- **Excel** (admin, direktor): qarzdorlar, barcha o'quvchilar, oylik hisobot (.xlsx).
- **Statistika** (direktor): tushum, oylik, o'quvchilar, qarzdorlik va davomat foizi.
- **Reyestr o'quvchilari** (kam ta'minlangan oila, davlat to'laydi): o'quvchi qo'shishda "🏛 Reyestr" ni tanlash mumkin (admin, direktor va **o'qituvchi** ham - hammasiga so'raladi). Bitta dars narxi **o'qituvchi ma'lumotida** (reyestr narxi) saqlanadi, har o'qituvchida har xil bo'lishi mumkin. Davomatda kelgan har bir dars uchun shu narx (dars paytidagi) o'qituvchi oyligiga **100%** qo'shiladi va **o'sha kunga qarab doimiy saqlanadi** - keyinroq o'qituvchining reyestr narxi oshirilsa/tushirilsa ham, o'tgan kunlardagi (allaqachon "keldi" deb belgilangan) yozuvlar narxi o'zgarmaydi, hatto o'sha eski kunning davomati keyinroq boshqa sababda (masalan bitta o'quvchini tuzatish uchun) qayta saqlansa ham. Reyestr o'quvchisi qarzdor hisoblanmaydi. "🏛 Reyestr belgilash" - mavjud o'quvchini reyestr/oddiy qilish (faqat admin/direktor, chunki mavjud o'quvchining holatini keyinroq o'zgartirish moliyaviy tarixga ta'sir qiladi).
- **Reyestrni yashirish/ochish** (direktor): yashirilgan reyestr o'quvchilar ro'yxat, davomat, qarzdor va hisobda ko'rinmaydi. Yashirin rejimda yangi qo'shilgan reyestr o'quvchilar ham yashirin bo'ladi. Ochilgan kundan hisoblanadi.
- **O'qituvchini tahrirlash** (direktor): ism, oylik turi/qiymati, reyestr dars narxi. Oylik qiymati **0** ham
  bo'lishi mumkin (masalan markaz boshlig'i o'zi ham bir guruhni olib borsa, lekin oylik olmasa) - bunday
  o'qituvchining oyligi doim 0 bo'lib hisoblanadi, guruh/o'quvchi soni va boshqa hisob-kitoblarga ta'sir qilmaydi.
- **Fayldan yuklash** (admin, direktor, o'qituvchi - o'z guruhi): guruhni tanlab, Excel (.xlsx) yoki Word (.docx) fayl yuboriladi, o'quvchilar shu guruhga oddiy (reyestrsiz) bo'lib qo'shiladi. Ustunlar: Familiya, Ism, Sinf, Telefon (sarlavhasiz ham bo'ladi). Takrorlar o'tkazib yuboriladi, xatolar ro'yxati beriladi.

## Mini App va yangi interfeys
- **Davomat Mini App** (o'qituvchi): "✅ Davomat" -> sahifa ochiladi. Har o'quvchi yonida oxirgi 3 ta dars (sana + belgi),
  qaysi kunlari kelmagani, telefon qo'ng'irog'i tugmasi. Oxirgi **2 hafta** ichida 2 yoki undan ko'p marta kelmagan bo'lsa
  ogohlantirish chiqadi (faqat oxirgi 3 ta darsga emas, 2 haftalik davrga qarab). "Batafsil" tugmasi orqali oxirgi 20 tagacha
  dars (taxminan 1 oy) ko'rinadi. Holatlar: ✅ keldi, ❌ kelmadi, 🕒 kechikdi, 📝 sababli. O'tgan kun davomatini ham
  tuzatish mumkin. Saqlanganda adminga PDF boradi, va **"❌ Kelmadi"** yoki **"🕒 Kechikdi"** deb belgilangan har bir
  o'quvchining ulangan ota-onasiga avtomatik Telegram xabari ketadi ("sababli" uchun bormaydi). Ota-onasi ulanmagan
  bo'lsa, shunchaki xabar yuborilmaydi (xato chiqmaydi).
- **Panel** (admin/direktor): tushum, qarzdorlar, davomat, 6 oylik grafik, guruhlar bo'yicha ko'rsatkichlar.
- **O'quvchilar bo'limi (Mini App)** (hamma, pastki "O'quvchilar" tab): guruh tanlab yoki qidirib o'quvchini topish,
  **bitta formada** yangi o'quvchi qo'shish (ism, familiya, sinf, telefon, guruh, admin/direktorga reyestr belgisi),
  qo'shgandan keyin forma guruh/sinfni saqlab, faqat ism-familiyani tozalab, ketma-ket tez qo'shishga imkon beradi.
  O'quvchi kartochkasida: to'lov kiritish, tahrirlash, boshqa guruhga ko'chirish, o'chirish. Admin/direktor shu yerdan
  yangi guruh ham yarata oladi (nomi + o'qituvchi). Admin va direktorga har bir guruh kartochkasida **"📝 Oxirgi
  davomat"** sanasi ham ko'rinadi - shu guruhda o'qituvchi oxirgi marta qachon davomat belgilaganini bildiradi
  (agar umuman olinmagan bo'lsa "hali olinmagan" deb ko'rsatiladi).
- O'quvchi kartochkasida **to'lovlar tarixi** (oxirgi 10 ta) va admin/direktor uchun **to'lovni bekor qilish**.
- Guruh va qidiruv ro'yxatlarida **"❌ Faqat qarzdorlar"** filtri, guruh kartochkasida qarzdorlar soni darhol ko'rinadi.
- O'qituvchi uchun pastki **"💰 Oylik"** tab: oy tanlab (oxirgi 6 oy), guruh-guruh tushum/to'laganlar, reyestr va jami oylik.
  Har bir guruh uchun qarzdorlar foizi va davomat foizi taqqoslab ko'rsatiladi,
  "eng yaxshi davomat" va "eng ko'p qarzdor" guruh alohida ajratib chiqariladi.
- Direktorga pastki **"👨‍🏫 Xodimlar"** tab: o'qituvchi qo'shish/tahrirlash/o'chirish, admin qo'shish/o'chirish, reyestr yashirish/ochish.
- Panelda **"📥"** tugmasi: qarzdorlar, barcha o'quvchilar va oylik hisobotni .xlsx qilib to'g'ridan-to'g'ri telefonga yuklab olish.
- Guruh kartochkasidagi **"⚙️"** (admin/direktor): guruh nomini o'zgartirish, o'qituvchisini almashtirish, guruhni o'chirish.
- O'quvchilar ro'yxatida (guruh ichida) **"📄"** tugmasi (faqat admin/direktor): shu guruhni **Word (.docx)** fayl qilib
  yuklab oladi — guruh nomi, o'qituvchi, dars kunlari/vaqti sarlavhada; jadvalda T/r, ism-sharifi, sinfi, telefoni
  avtomatik to'ldirilgan, "Kelgan sana", "Jami to'lov", "To'lagan summasi", "Sana" ustunlari bo'sh — qo'lda to'ldirish
  uchun (qog'ozdagi to'lov yig'ish ro'yxati o'rnini bosadi). Pastda yangi o'quvchi qo'shish uchun bir nechta bo'sh qator.
- **Fayl yuklab olish** (Excel va Word): Telegramning ichki brauzeri oddiy havola yuklashni to'g'ri ishlatmagani uchun,
  fayl havolasi qisqa muddatli (2 daqiqalik) token bilan alohida (tashqi) brauzerda ochiladi — shunda fayl haqiqatda
  qurilmaga yuklanadi, "havolani ochish" deb so'ramaydi.
- Davomatda **"Hammasi ❌"** tezkor tugmasi (bayram va h.k. uchun).
- **🔔 Bildirishnomalar**: davomat olinmagan guruhlar, qarzdorlar, reyestr narxi kiritilmagan o'qituvchilar — bitta ro'yxatda, bosib tegishli joyga o'tiladi. Belgi raqami Panel/Davomat sahifasida ko'rinadi.
- **Tuzatilgan xato:** qarzdorlar soni (guruh kartochkasi va bildirishnomada) oyning birinchi kunlarida, hali hech kim to'lov qilmagan paytda, noto'g'ri "0" ko'rsatayotgan edi.
- Autentifikatsiya: Telegram `initData` imzosi (BOT_TOKEN bilan HMAC), rol bazadan olinadi.
- Menyu bo'limlarga bo'lingan (O'quvchilar, Moliya, Guruh boshqaruvi, Hisobotlar, Xodimlar), `🏠 Asosiy menyu` tugmasi.
- Guruhlar: o'qituvchi -> guruh -> o'quvchi -> kartochka (bitta xabar tahrirlanadi), sahifalash, davomat tarixi.
- **Dars jadvali** (🗓): dars kunlari va vaqti; davomat olinmasa o'qituvchiga dars boshlangandan **10 daqiqa**dan keyin
  eslatma, hali ham olinmasa har **3 daqiqada** qayta eslatiladi; **3 soat** o'tib ham olinmagan bo'lsa,
  admin/direktorga qaysi o'qituvchi/guruh ekanini aniq ko'rsatib, sezilarli (🚨) ogohlantirish yuboriladi.
  Agar guruhga kun+vaqt belgilangan bo'lsa, **o'qituvchi** (yordamchisi ham) o'sha kunning bugungi davomatini faqat
  dars vaqtidan boshlab **3 soat ichida** kirita oladi - boshqa kunlarda yoki vaqt oralig'idan tashqarida esa yo'q.
  Admin/direktor bu cheklovdan mustasno (istalgan vaqtda, shu jumladan tuzatish uchun o'tgan kunlarni ham kirita oladi).
  Bir kun uchun davomat bir necha marta yuborilsa ham xavfsiz - yozuv ustma-ust yangilanadi, reyestr to'lovi
  hech qachon ikki marta hisoblanib ketmaydi. **Har bir dars kuni uchun alohida vaqt** kiritish mumkin (masalan
  dushanba 09:00, chorshanba 15:00, juma 16:30 - hammasi har xil bo'lishi mumkin) - dars jadvali formasida
  (Mini App'da ham, chatda "🗓 Dars jadvali" orqali ham) kunlarni belgilagandan keyin har biriga alohida vaqt
  kiritiladi. Eslatma va "3 soatlik oyna" cheklovi har bir kun uchun o'sha kunning o'z vaqtiga qarab hisoblanadi.
- Vaqt Toshkent bo'yicha (`TZ_OFFSET=5`).

## Guruhsiz qolgan o'quvchilarni tozalash (faqat direktor)
Xodimlar sahifasida, agar shunday o'quvchilar bo'lsa, **"🧹 Guruhsiz qolgan o'quvchilar"** bo'limi chiqadi:
guruhi (masalan eski kod versiyasi orqali) o'chirilgan-u, lekin o'zi texnik sabab bilan o'chmay qolgan o'quvchilar
ro'yxati va soni. **"🗑 Hammasini bittada o'chirish"** tugmasi — ularning barchasini bir zumda tozalaydi (agar
ulardan birortasida sertifikat yoki 189 ball belgisi bo'lsa, u hali ham arxivlanadi, butunlay o'chirilmaydi -
odatdagi o'chirish qoidasi bilan bir xil). Bunday o'quvchilar yo'q bo'lsa, bu bo'lim umuman ko'rinmaydi.

## Yordamchi o'qituvchi
Ba'zi o'qituvchilar botni o'zlari emas, yordamchilari orqali yuritishadi. Admin yoki direktor
Xodimlar bo'limida har bir o'qituvchi qatoridagi **"👥"** tugmasi orqali o'sha o'qituvchiga istalgancha
yordamchi biriktirishi mumkin (Telegram ID va ism-familiyasi bilan). Yordamchi:
- Katta o'qituvchining **barcha** guruhlarida xuddi o'qituvchining o'zidek ishlaydi - davomat oladi,
  guruhlarni ko'radi, o'quvchi qo'shadi va hokazo (teacher rolidagi barcha imkoniyatlar).
- **O'z oyligi yo'q** - uning ishi to'liq katta o'qituvchining hisobiga yoziladi, shuning uchun
  "💰 Oylik" bo'limi yordamchiga ko'rinmaydi (na Mini App'da, na chatda).
- Bir xil odam faqat bitta o'qituvchiga yordamchi bo'la oladi; o'qituvchini o'chirishda uning
  barcha yordamchilari ham avtomatik o'chiriladi.

## O'qituvchi oylik turlari
O'qituvchi qo'shish/tahrirlashda (faqat direktor) uch xil oylik turidan birini tanlash mumkin: **Foiz (%)**
(guruh tushumidan foiz), **O'quvchi boshiga** (har o'quvchi uchun belgilangan summa, kam to'lasa pastroq foiz
bilan), va **Aniq oylik** — masalan 1 500 000 so'm/oy — bu holda guruhlardagi o'quvchilar soni, tushum yoki
to'lovlardan qat'i nazar, o'qituvchi har oy aynan shu summani oladi (reyestr darslari bo'lsa, ular ustiga
qo'shiladi, chunki bu alohida davlat to'lovi).

**Direktor (yoki admin) ham dars bersa:** "➕ Yangi o'qituvchi" formasida o'zining Telegram ID'sini kiritsa
ham bo'ladi - bu holda uning roli ("direktor"/"admin") va hisobi butunlay saqlanib qoladi, faqat shu
guruh(lar) uchun oylik hisoblanishi uchun qo'shimcha yozuv qo'shiladi. U Xodimlar bo'limidagi
"O'qituvchilar" ro'yxatida ham ko'rinadi, guruh yaratish/tahrirlashda o'qituvchi sifatida tanlanishi
mumkin, oyligi ham normal hisoblanadi - lekin bu uning direktor/admin sifatidagi hech qanday huquqiga
(Panel, barcha guruhlarni ko'rish va h.k.) ta'sir qilmaydi. Shuningdek, pastki menyuda qo'shimcha
**"📝 Mening darslarim"** tabi paydo bo'ladi - bu yerda faqat o'ziga biriktirilgan guruh(lar) ko'rinadi
va xuddi oddiy o'qituvchidek davomat olish mumkin (davomat PDF'i ham boshqa guruhlardagidek admin/
direktorlarga yuboriladi).

## O'qituvchi oyligini direktor ko'rishi
Xodimlar bo'limidagi har bir o'qituvchi qatorida **"💰"** tugmasi bor — bosilsa, o'sha o'qituvchining to'liq
oylik tafsiloti ochiladi (xuddi o'qituvchining o'zi "💰 Oylik" bo'limida ko'radigani kabi): har bir guruh
bo'yicha tushum, to'laganlar/qarzdorlar soni, davomat foizi, reyestr hisob-kitobi va jami oylik summasi,
oylar bo'yicha ham (oxirgi 6 oy) ko'rish mumkin. Avval direktor faqat barcha o'qituvchilarning **yig'indi**
summasini (Panelda "O'qituvchilar oyligi" KPI) yoki Excel hisobotdagi jami raqamlarni ko'rar edi, endi har
bir o'qituvchining alohida tafsilotini ham to'g'ridan-to'g'ri Mini App'da ko'rish mumkin.

## Oylik ekranida qarzdor sonini bosib, o'sha oyning ro'yxatini ko'rish
"💰 Oylik" bo'limida oy tanlanganda (masalan o'tgan oy, noyabr), har bir guruh qutisidagi **"Qarzdor"**
ko'rsatkichi endi bosiladigan - bosilsa, "O'quvchilar" bo'limiga o'tib, aynan o'sha tanlangan oy uchun
qarzdor bo'lgan o'quvchilar ro'yxati ochiladi (joriy, masalan dekabr, oyi uchun emas). Ro'yxat tepasida
qaysi oy ko'rsatilayotgani ("📅 2026-11 oyi ma'lumotlari ko'rsatilmoqda") alohida belgilanadi, chalkashlik
bo'lmasligi uchun. Avval bu raqam faqat ko'rsatish uchun edi, bosilmas edi.

## O'qituvchiga avans berish (admin, direktor)
Ba'zi o'qituvchilar oyligidan oldin avans olib turishadi - buni tizimga kiritib, keyin oyligi hisoblanganda
avtomatik ayirib ko'rsatish mumkin. **Avans qaysi oyga kiritilsa, o'sha oyning oyligidan ayiriladi** (masalan
dekabrda berilgan avans - dekabr oyligidan kamayadi, noyabr oyligiga ta'sir qilmaydi).
- **Mini App**: Xodimlar bo'limida o'qituvchining "💰" tugmasi orqali ochilgan oylik sahifasida **"➕ Avans
  kiritish"** tugmasi bor - summasi va ixtiyoriy izoh bilan. Pastda shu oydagi barcha avanslar ro'yxati va
  har birini o'chirish (xato kiritilgan bo'lsa) imkoniyati ko'rsatiladi. Admin uchun Xodimlar bo'limi
  qisqartirilgan ko'rinishda: faqat o'qituvchilar ro'yxati va har birining "💰" tugmasi (avans kiritish uchun)
  ko'rinadi - o'qituvchi/admin qo'shish-tahrirlash-o'chirish, reyestr va filiallar bo'limlari faqat direktorga xos
  qolaveradi.
- **Chat**: "💰 Moliya" bo'limida **"💸 Avans kiritish"** tugmasi - o'qituvchini tanlab, summa va izoh kiritiladi.
- Oylik ko'rinishida endi uch qator chiqadi (agar shu oyda avans bo'lsa): **"Jami hisoblangan"** (guruhlar/reyestrdan
  hisoblangan to'liq summa), **"Avans olingan"** (ayriladigan summa, qizil rangda), **"Beriladigan"** (sof,
  qo'lga tegadigan summa - agar avans oylikdan ko'p bo'lib ketsa, bu manfiy ham chiqishi mumkin, direktorga
  o'qituvchi "qarzdor" ekanini bildiradi). Avans bo'lmagan oylarda oddiy "Jami oylik" ko'rinishida qoladi
  (o'zgarishsiz). O'qituvchining o'zi ham "💰 Oylik" bo'limida (va chatda "💰 Oylikni ko'rish"da) bu uch summani
  ko'radi, lekin avans kirita/o'chira olmaydi - faqat ko'rish uchun.

## O'qituvchilarni qidirish
"Xodimlar" bo'limida 5 tadan ko'p o'qituvchi bo'lsa, ro'yxat ustida qidiruv maydoni chiqadi - ism bo'yicha
yozib, kerakli o'qituvchini tezda topish mumkin.

## Oylik ekranidan qarzdor ro'yxatiga kirib, orqaga qaytish to'g'ri ishlaydi
Avval "💰 Oylik" ekranidan (yoki bildirishnomadan) qarzdor o'quvchilar ro'yxatiga kirib, "‹ orqaga" tugmasi
bosilsa, foydalanuvchi "O'quvchilar" bo'limining guruhlar ro'yxatida qolib ketar edi - endi to'g'ridan-to'g'ri
qaytib kelgan joyiga (masalan, Oylik ekraniga) qaytadi.

## O'qituvchilar reytingi (faqat direktor)
Panelda **"🏆"** tugmasi — barcha o'qituvchilarni solishtiruvchi ro'yxat: har biri uchun guruhlar/o'quvchilar soni,
joriy oy tushumi, qarzdorlar foizi va davomat foizi. Ro'yxat **eng kam qarzdorlikdan eng ko'pigacha** tartiblanadi
(eng yaxshi natija birinchi), va alohida "🏆 eng yaxshi davomat" / "⚠️ eng ko'p qarzdor" o'qituvchi ajratib
ko'rsatiladi. Panel'dagi filial filtri bilan birga ishlaydi — faqat shu filialdagi guruhlar bo'yicha hisoblanadi.
Hech qanday guruhi yo'q o'qituvchilar ro'yxatda ko'rinmaydi.

## Lidlar (potentsial o'quvchilar, faqat admin/direktor)
Hali ro'yxatdan o'tmagan, lekin qiziqish bildirgan odamlarni ("lid") kuzatib borish uchun. Mini App'da
**"🧲 Lidlar"** tab, bot chatida esa asosiy menyuda **"🧲 Lidlar"** tugmasi orqali ishlaydi (ikkisida ham bir
xil funksiya).
- **Qo'shish**: ism, familiya, qiziqqan sinf, telefon, manba (Instagram / tanishlar orqali / ko'chadagi
  reklama / boshqa), filial (bir nechta filial bo'lsa) va izoh kiritiladi.
- **Bosqichlar**: 🆕 Yangi → 📞 Bog'lanildi → 🎓 Sinov darsida → 🎉 O'quvchi bo'ldi / ❌ Voz kechdi.
- **"🎉 O'quvchi qilish"**: guruh tanlanadi, lidning ma'lumotlari asosida yangi o'quvchi yozuvi avtomatik
  yaratiladi (qayta kiritish shart emas), lid "O'quvchi bo'ldi" deb yopiladi.
- **"❌ Voz kechish"**: sababini yozish mumkin (ixtiyoriy), lid yopiladi.
- **5 kunlik eslatma**: agar lid qo'shilganidan beri 5 kun o'tib hali qaror qilinmagan bo'lsa (hali Yangi/
  Bog'lanildi/Sinov darsida holatida), admin va direktorga har kuni (ertalab) eslatma xabari boradi - qaror
  qilinmaguncha har kuni takrorlanadi. **Agar sinov darsi sanasi belgilangan bo'lsa, bu 5 kunlik eslatma
  o'chadi** - o'rniga sinov darsi kuni va undan keyingi kunlarda (natija bo'lmasa) eslatiladi.
- **Sinov darsi sanasi**: "Sinov darsida" bosqichiga o'tganda sana kiritish so'raladi (ixtiyoriy, keyinroq
  ✏️ Tahrirlash orqali ham qo'shish/o'zgartirish mumkin). O'sha kuni ertalab "bugun sinov darsi bor" eslatmasi
  keladi; agar sinov darsidan keyin ham qaror qilinmasa (o'quvchi qilinmasa yoki voz kechilmasa), ertasi kundan
  boshlab har kuni qayta eslatiladi (yuqoridagi 5 kunlik eslatma mexanizmi orqali).
- **✏️ Tahrirlash**: lidning istalgan maydonini (ism, familiya, telefon, sinf, manba, izoh) keyinchalik
  o'zgartirish mumkin - xato kiritilgan bo'lsa, o'chirib qayta qo'shish shart emas.
- **📊 Statistika**: manba bo'yicha nechta lid kelgani va ularning necha foizi o'quvchi bo'lganini (konversiya),
  shuningdek eng ko'p takrorlanadigan "voz kechish" sabablarini ko'rsatadi - qaysi reklama kanali samaraliroq
  ekanini va narx/shartlar bo'yicha qaysi e'tirozlar ko'p uchrashini bilish uchun.
- **Qaysi fanga (guruhga) kelmoqchi**: lid qo'shilayotganda yoki keyinroq tahrirlashda, u sinov uchun qaysi
  guruhga (demak qaysi fanga) biriktirilishi ham tanlanadi (ixtiyoriy). Guruh tanlangan lid hali "Lidlar"
  bo'limida ochiq turadi (bosqichlar o'zgarmaydi), lekin shu bilan birga **o'sha guruhning o'qituvchisiga ham
  ko'rinadi**: "O'quvchilar" bo'limida guruh ichida va davomat olish ekranida u "🧲 lid (sinov)" deb alohida
  belgilanib chiqadi - o'qituvchi uni ham davomatga belgilay oladi (kelgan/kelmagan/kechikkan/sababli),
  lekin bu **to'lov yoki qarzdorlik hisobiga umuman kirmaydi** (lidning davomati alohida saqlanadi, oddiy
  o'quvchilar jadvaliga aralashmaydi). Davomat yuborilganda adminga/direktorga boradigan PDF hisobotda ham
  lid ekani "(lid)" deb va "Shundan N ta lid (sinov o'quvchisi)" deb alohida ko'rsatiladi - admin xabarni
  o'qishi bilan bu kishi hali rasmiy o'quvchi emas, sinovda ekanini biladi. "🎉 O'quvchi qilish" bosilganda,
  agar lid allaqachon biror guruhga biriktirilgan bo'lsa, o'sha guruh tanlov ro'yxatida avtomatik tanlangan
  holda chiqadi (qayta tanlash shart emas, lekin xohlasa boshqasini tanlashi mumkin).

## To'lov kiritishda oy tanlash va necha oylik qarzdorlik
Ko'pchilik oila oyligi keyingi oyda tushgani uchun, o'tgan oy to'lovini keyingi oyda to'laydi (masalan
dekabrda noyabr oyi uchun to'laydi). Shu sababli to'lov kiritishda (admin/direktor, Mini App'da ham,
chatda ham) endi **qaysi oy uchun** ekanini tanlash mumkin - joriy oy avtomatik tanlangan bo'ladi, lekin
o'tgan oylardan birini ham tanlash mumkin. Shunda o'tgan oy uchun kiritilgan to'lov **aynan o'sha oyning**
qarzini yopadi, joriy oy esa (agar hali to'lanmagan bo'lsa) qarzdor bo'lib qolaveradi - ikkalasi
aralashib ketmaydi. O'quvchi bir necha oy ketma-ket to'lamagan bo'lsa, "❌ qarzdor" belgisi yonida
necha oydan beri qarzdorligi ham ko'rinadi (masalan "❌ qarzdor (3 oy)").

**Muhim:** necha oylik qarzdorlik hech qachon bot ishga tushgan oydan (hozircha **2026-11** qilib
qo'yilgan, `bot/db.py`dagi `DEBT_FLOOR_MONTH_DEFAULT`) oldinga hisoblanmaydi - undan oldin tizim
ishlatilmagani uchun, "ma'lumot yo'qligi" qarzdorlik sifatida ko'rsatilmaydi. Kerak bo'lsa, bu sanani
`settings` jadvalidagi `qarzdorlik_boshlanish_oyi` kaliti orqali o'zgartirish mumkin. **Har bir filial
boshqa vaqtda ishga tushgan bo'lishi mumkin** (masalan bir filial noyabrdan, boshqasi dekabrdan) -
shuning uchun filial tahrirlash formasida ("🏢 Filiallar") **"Qarzdorlik qaysi oydan hisoblansin"**
maydoni bor - shu filial uchun alohida boshlanish oyi belgilanadi (bo'sh qoldirilsa, markazning
umumiy sozlamasi ishlatiladi). Masalan dekabrdan boshlangan filialga "2026-12" qo'ysangiz, o'sha
filialdagi o'quvchilar uchun noyabr oyi hech qachon qarzdorlik sifatida ko'rsatilmaydi.
**O'quvchining o'zi qo'shilgan sanasi ham hisobga olinadi**: filial noyabrdan ishlayotgan bo'lsa ham,
1-dekabrda qo'shilgan o'quvchi hech qachon noyabr uchun qarzdor hisoblanmaydi - faqat o'zi
qo'shilgandan keyingi oylar uchun (bu avtomatik, hech qanday sozlash talab qilmaydi, hozirgi
o'quvchilarga ham darhol qo'llaniladi).

**O'tgan oy to'lovi ro'yxatda darhol ko'rinadi**: o'quvchi joriy oy uchun qarzdor bo'lsa-da, agar
undan oldingi oy (joriy oydan bir oy oldin) uchun to'lagan bo'lsa, shu summa o'quvchi qatorida
("❌ qarzdor" belgisi ostida) yashil rang bilan ko'rsatiladi - to'lovlar tarixini alohida ochib
ko'rishga hojat qolmaydi.

## Qarzdorlarga to'lov eslatmasi (faqat direktor)
Panel sahifasida (yuqorida) **"📢"** tugmasi — shu oydagi **barcha** qarzdor o'quvchilarning ulangan ota-onalariga
avtomatik Telegram xabari yuboradi ("Hurmatli ota-ona! [O'quvchi] uchun [oy] oyi kurs to'lovini hali amalga
oshirmagansiz..."). Agar Panelda filial tanlangan bo'lsa, faqat o'sha filialdagi qarzdorlarga yuboriladi.
Har bir guruh kartochkasida ham alohida **"📢 Shu guruh qarzdorlariga xabar"** tugmasi bor — faqat o'sha bitta
guruhning (demak, o'sha o'qituvchining) qarzdorlariga yuboradi. Reyestr o'quvchilari hech qachon qarzdor
hisoblanmagani uchun ularga xabar bormaydi. Ota-onasi hali ulanmagan qarzdorlar bo'lsa, ularning ismlari
yuborilgandan keyin chiqadigan xabarda ko'rsatiladi. Bu funksiya faqat direktorga ko'rinadi, admin/o'qituvchiga yo'q.

## Yangi o'quvchi qo'shishda telefon va sana majburiy
Yangi o'quvchi qo'shilayotganda (admin, direktor, o'qituvchi - hammasi uchun, Mini App'da ham, chatda ham)
endi **telefon raqami** va **qo'shilgan sana** majburiy - bo'lmasa saqlanmaydi. Mini App'da sana maydoni
avtomatik bugungi kun bilan to'ldirilgan holda chiqadi (xohlasa o'zgartirishi mumkin), chatda esa "📅 Bugun"
tugmasi yoki sanani qo'lda yozish (masalan 24.11.2026) orqali kiritiladi. **Bu qoida faqat yangi qo'shiladigan
o'quvchilarga tegishli** - bazada avvaldan mavjud, telefon raqami yoki sanasi kiritilmagan o'quvchilar
o'zgarishsiz qoladi va ularni tahrirlashda bu maydonlar majburiy emas.

## O'qituvchi o'quvchi ustida harakat qilganda admin/direktorga xabar
O'qituvchi Mini App orqali o'quvchi **qo'shsa** yoki uning ma'lumotlarini (ism, familiya, sinf, telefon, guruh)
**o'zgartirsa**, o'quvchining filialiga biriktirilgan admin(lar)ga va direktorga Telegram orqali darhol xabar
ketadi - o'quvchi ismi, qaysi guruhga qo'shilgani/qanday o'zgargani va qaysi o'qituvchi tomonidan bajarilgani
ko'rsatiladi. Admin yoki direktorning o'zi bajargan harakatlar uchun xabar yuborilmaydi (ular allaqachon xabardor).
Har bir o'quvchi profilida **"➕ Qo'shdi: <ism> (o'qituvchi/admin/direktor)"** qatori ham ko'rsatiladi - lekin bu
faqat shu funksiya qo'shilgandan keyin **yangi qo'shiladigan** o'quvchilar uchun ishlaydi; bazada avvaldan mavjud
bo'lgan o'quvchilar uchun bu ma'lumot hech qachon saqlanmagan edi, shuning uchun ularni tahrirlash ham bu qatorni
paydo qilmaydi - faqat o'zgartirilgani haqida admin/direktorga xabar ketadi.

## O'quvchini muzlatish (tanaffusga chiqarish)
Ba'zi o'quvchilar orada ikki-uch oylab tanaffus qilib, keyin yana kelishni davom ettirishadi. Bunday o'quvchini
butunlay o'chirib tashlamasdan, **"❄️ Muzlatish"** qilish mumkin (o'quvchi kartochkasida, "✏️ Tahrirlash" tugmasi
yonida — Mini App'da ham, chatda ham). Muzlatilgan o'quvchi:
- Hech qachon **qarzdor** hisoblanmaydi (❄️ belgisi bilan ko'rsatiladi, qarzdorlar sonidan chiqarib tashlanadi,
  qarzdorlarga avtomatik to'lov eslatmasi ham bormaydi).
- **Davomat** ro'yxatida chiqmaydi - o'qituvchi tanaffusdagi o'quvchiga davomat belgilamaydi.
- Guruh/o'quvchilar ro'yxatida, qidiruvda va hisobotlarda hali ham ko'rinadi (❄️ belgisi bilan), shuning uchun
  qaytib kelganda topib, **"♨️ Qayta faollashtirish"** tugmasi bilan oson qaytarish mumkin.
Muzlatish/qaytarish - admin, direktor va o'qituvchi uchun ham ochiq (kundalik ishda shuni ko'proq o'qituvchi
payqaydi).

## Filiallar
O'quv markaz bir nechta filial (shahar/tuman bo'limi) bilan ishlashi mumkin. Direktorga **"👨‍🏫 Xodimlar"** bo'limida
**"🏢 Filiallar"** bo'limi: filial qo'shish/nomini o'zgartirish/o'chirish (faqat direktor huquqi). Guruh
qo'shish/tahrirlashda (admin/direktor) guruhga filial tanlanadi (ixtiyoriy — filialsiz ham bo'lishi mumkin).
Yangi o'qituvchi yoki admin qo'shishda ham (Xodimlar bo'limi) filial so'raladi (ixtiyoriy, keyinroq ham
o'zgartirish/qo'shish mumkin). O'qituvchi uchun bu faqat ma'lumot uchun (u olib boradigan guruhlar istalgan
filialda bo'lishi mumkin). **Admin uchun esa bu haqiqiy cheklov**: agar adminga filial biriktirilgan bo'lsa,
u **faqat shu filialni** ko'radi va boshqara oladi — guruhlar, o'quvchilar (qidirish ham), Panel, Excel
hisobotlar, bildirishnomalar va lidlar faqat o'z filiali bo'yicha chiqadi; boshqa filialga guruh/lid
yaratish, o'zgartirish yoki o'chirish, boshqa filial guruhiga o'quvchi qo'shish rad etiladi. Filialga
biriktirilmagan (ixtiyoriy, bo'sh qoldirilgan) admin esa avvalgidek hamma filialni ko'radi. Direktorga bu
cheklov hech qachon qo'llanilmaydi — direktor doim hammasini ko'radi. **Panel** sahifasida filial bo'yicha
filtr chiplari bor —
"🏢 Barchasi" yoki aniq bitta filialni tanlab, shu filialning tushumi, qarzdorlari, davomat foizi, 6 oylik grafigi
va (direktorga) o'sha filialdagi guruhlar uchun hisoblangan o'qituvchilar oyligi alohida ko'rsatiladi. Panelda
tanlangan filial **"O'quvchilar" bo'limidagi guruhlar ro'yxatiga ham tegishli** — Panelda masalan "Karmana"ni
tanlasangiz, O'quvchilar bo'limiga o'tganingizda ham faqat Karmana guruhlari ko'rinadi, boshqa filial guruhlari
chiqmaydi (qaysi filialni ko'rib tursangiz, hammasi o'sha filialga mos keladi). Filial
o'chirilsa, undagi guruhlar o'chmaydi — faqat filialsiz holatga o'tadi. Filiallar funksiyasi qo'shilishidan oldin
yaratilgan barcha guruhlar (hozirgi asosiy markaz) avtomatik "filialsiz" holatda qoladi — hech qaysi filialga
majburan biriktirilmaydi, "Barchasi" ko'rinishida baribir hisoblanadi. Agar ularni ham bitta filialga (masalan
"Asosiy") yig'moqchi bo'lsangiz, filial ichida **"📥 Filialsiz guruhlarni bu filialga ko'chirish"** tugmasi bor —
hali hech qaysi filialga biriktirilmagan barcha guruhlarni bir bosishda shu filialga o'tkazadi (allaqachon boshqa
filialga biriktirilgan guruhlarga tegmaydi). Agar o'tmishda biror guruh o'chirilgan bo'lsa-yu, uning to'lovlari
tarix sifatida saqlanib qolgan bo'lsa — bunday to'lovlarning qaysi filialga tegishli ekani endi aniqlanmaydi,
shuning uchun **aniq bitta filial tanlanganda** ular hisobga kirmaydi ("🏢 Barchasi"da esa to'liq hisoblanadi).
Bunday holatda Panelda sariq ogohlantirish chiqib, qancha summa va nega ko'rinmayotgani tushuntiriladi.

## Reyestr narxi filial bo'yicha alohida
Ba'zi o'qituvchilar bir nechta filialda ham reyestr guruh olib boradi, lekin bitta filialdan boshqasidan farqli
summa olishi (yoki umuman pul olmasligi) kerak bo'ladi. Shu sababli, o'qituvchi tahrirlash ekranida (Mini App'da
Xodimlar bo'limi, chatda "✏️ O'qituvchini tahrirlash") umumiy/standart reyestr narxi bilan bir qatorda,
**o'qituvchi guruh olib boradigan har bir filial uchun alohida narx maydoni** chiqadi (faqat o'qituvchida 2+
filialda guruh bo'lsa ko'rinadi). Bitta filial uchun alohida narx belgilansa, o'sha filialdagi reyestr
o'quvchilar uchun davomat olinganda **shu narx** ishlatiladi (umumiy narx emas) — masalan bitta filialdan pul
olmasin desangiz, shu filial qatoriga 0 kiritasiz. Narx kiritilmagan filiallar uchun umumiy/standart narx
ishlatilaveradi. Direktor bu narxlarni o'zgartira oladi, admin esa (o'z filiali doirasida) faqat ko'ra oladi.

## Sertifikatlar
Pastki **"🎓 Sertifikat"** tab (hamma rollar). Guruhni tanlab, o'quvchini oching — har bir fan bo'yicha
(Matematika, Fizika, Kimyo, Biologiya, Ona tili va adabiyot, Ingliz tili, Rus tili, Tarix, Geografiya, Informatika)
sertifikat belgilanadi: fan nomini bosib, darajasini tanlang (A+, A, B+, B, C+, C). O'qituvchi o'quvchi kartochkasida
qaysi fanlardan sertifikati borligini darhol ko'radi (ro'yxatda 🎓 belgisi bilan). Alohida **"🏆 189 bormi?"** tugmasi —
bosilganda o'quvchi 189 ball (milliy sertifikat) olgan deb belgilanadi, ro'yxatda boshqacha (oltin) rangda ajralib turadi.
189 ball olgan yoki sertifikati bor o'quvchi guruhdan o'chirilsa (kursdan ketsa) ham, uning ma'lumotlari **o'chmaydi** —
yashirin holatda saqlanadi va "🏅 Bitirganlar" ro'yxatida (Sertifikat tab'ining yuqorisida) yil oxirida hisob-kitob
qilish uchun ko'rinib turadi. Sertifikati yo'q oddiy o'quvchi o'chirilsa, odatdagidek butunlay o'chiriladi.

## Ota-onalar uchun (faqat ko'rish)
O'quvchi kartochkasida (chatda "📚 Guruhlar" -> o'quvchi, yoki Mini App'da "👪 Ota-onaga havola") maxsus havola
yaratiladi. Ota-ona shu havolani bosib botni ochsa, `/parent` Mini App sahifasida farzandining sinfi, guruhi,
shu oy to'lov holati (**to'langan/to'lanmagan — faqat shu, summasi ko'rsatilmaydi**) va oxirgi darslar davomati
ko'rinadi — hech narsani o'zgartira olmaydi. To'lov summasi maxfiy saqlanadi, faqat xodimlarga (admin, direktor,
o'qituvchi) Mini App'da ko'rinadi. Bir nechta farzand bo'lsa, hammasi ro'yxatda chiqadi. Havola doimiy ishlaydi
(muddati tugamaydi), istalgan vaqt qayta yuborilishi mumkin. Har bir farzand kartochkasida
**"🔓 Ushbu farzand bilan bog'lanishni bekor qilish"** tugmasi bor — bosilsa (tasdiqlagandan keyin) shu
bog'lanish bazadan butunlay o'chiriladi, ota-ona endi o'sha o'quvchi haqida hech narsa ko'rmaydi (boshqa
farzandlari bilan bog'lanish, agar bo'lsa, o'zgarmay qoladi). Havola doimiy (o'zgarmas) bo'lgani uchun, bekor
qilingandan keyin **o'sha eski havolani qayta bossa ham endi avtomatik qayta ulanib qolmaydi** — tizim buni
eslab qoladi va "markazga murojaat qiling" deb javob beradi (boshqa ota-ona, masalan otasi, bu bog'lanishni
bekor qilgan onasidan mustaqil ravishda hali ham bog'lana oladi).
Havolani **kim bossa, o'sha ota-ona sifatida bog'lanadi** — tizim bu kishi haqiqiy ota-ona ekanligini tekshirmaydi,
shuning uchun havolani faqat haqiqiy ota-onaga yuborish kerak. Buning uchun havola yonida **"📤 Telegramda ulashish"**
(Telegramning o'z ulashish oynasi orqali to'g'ridan-to'g'ri kerakli kishiga yuboriladi) va, agar o'quvchining telefon
raqami kiritilgan bo'lsa, **"💬 WhatsApp'da yuborish"** tugmalari bor (WhatsApp'da shu raqamga tayyor xabar bilan ochiladi).
Qaysi o'quvchining ota-onasi ulangan-ulanmaganini **o'qituvchi, admin va direktor hammasi** ko'radi: o'quvchilar
ro'yxatida har bir ism yonida 👪✅ (ulangan) yoki 👪❌ (ulanmagan) belgisi, o'quvchi kartochkasida esa to'liq
"Ota-ona ulangan / ulanmagan" yozuvi chiqadi.

## Chat menyusi (WEBAPP_URL o'rnatilganda)
Mini App to'liq ishlayotgan bo'lsa, chat menyusi ikki tugmaga qisqaradi: **"📱 Ilovani ochish"** (bosilganda
alohida xabarda ishonchli inline tugma yuboradi — doimiy klaviaturadagi web_app tugmasi ba'zi hollarda eskirgan
imzo bilan ochilib xato berishi mumkin edi, shuning uchun shunday qilindi) va
**"📤 Fayldan yuklash"** (direktorga qo'shimcha **"📈 Statistika"**). Hamma boshqa funksiya (davomat, o'quvchilar,
moliya, xodimlar, dars jadvali, to'lov, qarzdorlar) Mini App ichida. Eski chat buyruqlari (masalan "📚 Guruhlar",
"🔎 Qidirish" va h.k.) — ularning matnini kimdir yuborsa ham (eski klaviatura keshi, odat bo'yicha yozish) —
Mini App'da bor bo'lgani uchun endi ishlamaydi, o'rniga "Mini App'dan foydalaning" deb javob qaytaradi.
`WEBAPP_URL` o'rnatilmagan bo'lsa (Background Worker holatida), bot avtomatik eski, to'liq chat menyusiga qaytadi -
hech narsa buzilmaydi, faqat qulaylik yo'qoladi.

## Nazorat/sinov natijalari
O'quvchilar bo'limida guruh ichida **"📝"** tugmasi (nazorat natijalari). O'qituvchi/admin/direktor
yangi nazorat yaratadi (nomi, maksimal ball, sana), so'ng shu guruhdagi hamma o'quvchiga baho kiritadi
(bitta ekranda, ketma-ket) — har bir o'quvchiga **ball** bilan bir qatorda **daraja** ham tanlanadi
(A+, A, B+, B, C+, C — tanlov ro'yxatidan, qo'lda yozilmaydi). Har bir nazorat uchun guruh o'rtacha balli
ko'rinadi. O'quvchi kartochkasida oxirgi 10 ta nazorat natijasi (ball va daraja bilan) ko'rinadi. Ota-ona
sahifasida ham farzandining oxirgi 5 ta nazorat natijasi (ball + daraja) chiqadi. Baholarni saqlagandan
keyin **"👪 Ota-onalarga yuborish"** tugmasi: shu nazorat natijasi (ball va daraja bilan) ulangan har bir
o'quvchining ota-onasiga avtomatik xabar qilib yuboriladi. Ota-onasi hali ulanmagan o'quvchilar bo'lsa,
ularning ismi o'qituvchiga shu yerning o'zida ko'rsatiladi — shulardan "👪 Ota-onaga havola" orqali
ulanish mumkin.

## AI kassir (chatda)
Admin/direktor chatdagi **"🤖 AI kassir"** tugmasini bosib, to'lovlarni oddiy gap bilan yozadi (bitta xabarda
20 tagacha: "Aziza 300 click, Bekzod 450 naqd, Madina 400 noyabr uchun") yoki chek rasmini yuboradi. Claude
faqat ism, summa, oy va to'lov usulini ajratib beradi, o'quvchini bot bazadan o'zi topadi.
- **✅ Saqlash bosilmaguncha hech narsa yozilmaydi**; tugma bir necha marta bosilsa ham to'lov bir marta yoziladi.
- Ism bir nechta o'quvchiga mos kelsa yoki imlosi boshqacha bo'lsa, bot tugmalar bilan qaysi o'quvchi ekanini so'raydi.
- Shu oy uchun to'lov allaqachon bo'lsa, ogohlantiradi. Oy aytilmasa joriy oy olinadi, "📅 Oyni o'zgartirish"
  ro'yxatdagi **hamma** to'lovning oyini o'zgartiradi.
- Chekda o'quvchi ismi bo'lmasa (Click/Payme'da odatda yo'q), rasm tagiga yoki keyingi xabarda yoziladi.
- Filial admini faqat o'z filialidagi o'quvchilarga to'lov yoza oladi.
- To'lov usuli saqlanadi va to'lovlar tarixida hamda chekda ko'rinadi (qo'lda kiritilgan to'lovda bo'sh).
- AI chekning haqiqiyligini **tekshira olmaydi** - pul tushganini kassir o'zi tekshirishi kerak.
- `ANTHROPIC_API_KEY` kerak. Xabar matni va chek rasmi Anthropic'ga yuboriladi, o'quvchilar ro'yxati yuborilmaydi.

## Dars jadvallarini guruh nomidan to'ldirish
**O'quvchilar → 🗓** tugmasi (admin/direktor) jadvali yo'q guruhlarni bitta ekranda chiqaradi, kun va vaqt guruh nomidan
oldindan to'ldiriladi: "A1 Toq kunlar 10:00 12:00" → Du Ch Ju 10:00. Toq = Du Ch Ju, juft = Se Pa Sh, birinchi vaqt -
boshlanishi. Hech narsa tasdiqsiz saqlanmaydi. Nomi va jadvali boshqacha guruhlar alohida ko'rsatiladi va o'zi belgilanmaydi.
Filial admini faqat o'z filialini ko'radi. Har kuni har xil vaqt bo'lsa, guruhning ⚙️ sozlamasidan kiritiladi.

## Bitta o'quvchi, bir nechta guruh
Har guruh uchun alohida `students` qatori qoladi (to'lov, davomat, qarz va oylik shunga bog'langan), bitta odamning qatorlari
`person_id` bilan bog'lanadi (`bot/odam.py`). O'quvchi kartasida **➕ Yana bir guruhga qo'shish**, boshqa guruhlari va ✂️ ajratish bor.
Eski yozuvlar **O'quvchilar → 🔗 Ikki guruhda o'qiydiganlar** ekranida tasdiqlab bog'lanadi. Panel, statistika va AI yordamchidagi
umumiy sonda bog'langan o'quvchi bitta sanaladi, guruhlar kesimida har birida ko'rinadi. Ism/sinf/telefon o'zgarsa hamma guruhida
o'zgaradi, bitta guruhiga ulangan ota-ona hammasidan xabar oladi.

## AI yordamchi (chatda, faqat direktor)
**"🧠 AI yordamchi"** tugmasi (yoki `/yordamchi`) bosilgach, savol oddiy gap bilan yoziladi: "qaysi guruhda qarzdor
ko'p?", "kim ketma-ket 3 ta dars qoldirdi?", "bugun qancha pul tushdi?". Davomini ham so'rash mumkin: "o'tgan oychi?".
- AI faqat savolni tushunib, hisobot va parametrlarni (oy, filial, guruh...) tanlaydi. **Raqamlarni bot bazadan
  hisoblaydi** (`bot/hisobot.py`), ta'riflari Paneldagi bilan bir xil.
- Javob tepasida qaysi hisobot, oy va filial/guruh olingani yoziladi: AI savolni noto'g'ri tushunsa, shundan ko'rinadi.
- Bazani o'zgartira olmaydi, faqat o'qiydi.
- **📢 Xodimlarga xabar** (`bot/xabar.py`): "Hamma ustozlarga yoz: ertaga 10:00 da yig'ilish", "Nodiraga yoz...", "bugun davomat
  olmaganlarga eslat". Avval xabar ko'rinishi va kimga borishi ko'rsatiladi, **faqat ✅ Yuborish bosilgach ketadi**. Xodimga qizil
  hoshiya va animatsiya bilan keladi, chat tepasiga qadaladi, "✅ O'qidim" bosilguncha turadi. Direktor kim o'qiganini jonli ko'radi;
  1 soatda o'qimaganlarga bir marta avtomatik eslatiladi (08:00-21:00). O'quvchi va ota-onalarga bu yo'l bilan yuborilmaydi.
- "Nimalarni so'rasam bo'ladi?" deb yozilsa, hamma imkoniyatlari ro'yxati chiqadi (pul, davomat, o'quvchilar, jadval, lidlar...).
- "Bazada nimalarni tekshirishim kerak?": takror o'quvchi, ortiqcha to'lov, telefoni/jadvali/filiali yo'qlar.
  Bittasini alohida ham so'rash mumkin ("jadvali yo'q guruhlar"), takrorlar faqat bitta guruh ichida qidiriladi.
- "Taxminiy qarz" faqat taxmin: bazada oylik narx saqlanmaydi, o'quvchining oxirgi yoki guruhidagi o'rtacha to'lovi olinadi.
- Anthropic'ga savol matni (oldingi savol bilan) va filial nomlari yuboriladi, o'quvchilar ro'yxati va hisobotlar yuborilmaydi.
- Yangi hisobot qo'shish: `hisobot.py` da funksiya yozib, `REPORTS` ga va `yordamchi.py` dagi `PROMPT` ga qo'shiladi.

Keyingi AI rejalari: [REJALAR.md](REJALAR.md).

## Guruh tushumi nimadan yig'ilgan
**Faqat direktorga** ko'rinadi. Panelda guruh kartasidagi **"💵 Tushum qaysi to'lovlardan?"** tugmasi tanlangan oydagi har bir to'lovni ko'rsatadi
(kim, qancha, qachon kiritilgan) va 🗑 bilan o'chirish mumkin. O'quvchilar ro'yxatida ko'rinmaydigan to'lovlar
⚠️ bilan belgilanadi: o'chirilgan (arxivdagi) yoki boshqa guruhga o'tgan o'quvchi, bir oyda bir nechta to'lov.
O'quvchini o'chirish uning to'lovlarini o'chirmaydi (tarix saqlanadi), shuning uchun ular tushumda qoladi.
Shu oy uchun to'lovi bor o'quvchi o'chirilayotganda (ilovada va chatda) ogohlantirish chiqadi va xodim tanlaydi:
to'lovi qolsin yoki **shu oydagi** to'lovi ham birga o'chsin. O'tgan oylar to'lovlariga hech qachon tegilmaydi.

## To'lov cheki
To'lov kiritilganda chek (PDF) **endi avtomatik yuborilmaydi** (vaqt yo'qotmaslik uchun) — faqat talab bo'yicha:
Mini App'da o'quvchi kartochkasidagi "📜 To'lovlar tarixi"da har bir to'lov qatorida **"🧾"** tugmasi, chatda esa
to'lov qabul qilingan tasdiq xabari ostida **"🧾 Chek olish"** tugmasi bor — bosilganda PDF chek (markaz nomi,
o'quvchi, sinf, guruh, oy, sana, kim qabul qildi, summa) shu tugmani bosgan xodimga yuboriladi. Ota-onaga
to'lov haqida hech qachon alohida xabar yuborilmaydi (ota-ona to'lov holatini istalgan vaqt `/parent` sahifasida
o'zi ko'rishi mumkin). Markaz nomini `CENTER_NAME` muhit o'zgaruvchisi orqali o'zgartirish mumkin (standart:
"O'quv markazi").

## O'chirilgan o'quvchilar arxivi (faqat direktor)
O'quvchi o'chirilganda (yoki guruhdan chiqarilib, sertifikat/189 ball belgisi bo'lmasa ham) endi **hech qachon
butunlay bazadan o'chmaydi** — avvalgidek faqat sertifikat/189 ball bo'lgan o'quvchilar saqlanib, qolganlari
butunlay o'chirilardi, endi **barchasi arxivlanadi**. O'quvchining to'lovlar, davomat, nazorat/sertifikat
tarixi butunlay saqlanib qoladi. Direktor uchun Mini App'ning "👤 Xodimlar" bo'limida **"🗄 Arxivlangan
o'quvchilar"** tugmasi bor — u yerda o'chirilgan o'quvchilarni (ism, qidirish orqali) topib, ustiga bosib
uning asosiy ma'lumotlari, to'lovlar tarixi, davomat tarixi va nazorat/sertifikat natijalarini ko'rish mumkin.
Arxivdagi o'quvchi faol ro'yxatlarda, guruhlarda va hisobotlarda ko'rinmaydi (faqat shu alohida bo'limda).
Har bir arxivlangan o'quvchi uchun **kim o'chirgani, qaysi sanada o'chirilgani va o'chirilish paytida qaysi
guruhda o'qigani** ham ko'rinadi (ro'yxatda va tafsilot sahifasida).

## XATO TUZATISH: o'qituvchi dars kuni bo'lmagan kunga davomat kiritolmaydi
Avval o'qituvchi (faqat bugungi kun uchun emas) o'tgan kunlarga ham, guruhning haqiqiy dars kuni bo'lmasa ham,
davomat kiritib (masalan reyestr o'quvchisiga "keldi" deb belgilab) qo'yishi mumkin edi - bu reyestr pulini
sun'iy ko'paytirishga imkon berardi (bir kunlik darsni bir necha marta "kelgan" deb belgilab, har biriga alohida
pul yozdirish). Endi guruhda dars kunlari (lesson_days) belgilangan bo'lsa, o'qituvchi faqat o'sha kunlarga
davomat kirita oladi (istalgan o'tgan/bugungi sana uchun) - boshqa kunga urinsa "Bu kun guruhning dars kuni
emas" xabari chiqadi. Admin/direktor uchun bu cheklov yo'q (ular istalgan sanaga tuzatish kiritishi mumkin).
Guruhda dars kunlari umuman belgilanmagan bo'lsa, cheklov yo'q (avvalgidek).

## XATO TUZATISH: lid orqali/fayldan qo'shilgan o'quvchi bugun qo'shilgan bo'lsa ham "qadimdan qarzdor" ko'rinardi
Lid "O'quvchi qilib qo'shilganda" (ham Mini App'dan, ham chatdan "🎉 O'quvchi qilish" orqali) va faylga (Excel/Word)
o'quvchilar ro'yxatini yuklab ko'p o'quvchi bir yo'la qo'shilganda, o'quvchining "qo'shilgan sana"si (joined_at)
umuman yozilmay qolardi. Natijada qarzdorlik hisoblashda bazaning umumiy "boshlanish oyi"ga tayanib, yangi
qo'shilgan o'quvchi xuddi markaz ishga tushgan kundan beri qarzdor bo'lib ko'rinib qolardi (masalan bugun
qo'shilgan o'quvchi "7 oy qarzdor" bo'lib chiqishi mumkin edi) - bu juda g'alati va ishonchsiz ko'rinib,
adminni chalkashtirib, hatto haqiqiy (endigina qabul qilingan) o'quvchini xato/keraksiz deb o'chirib
yuborishiga sabab bo'lishi mumkin edi. Endi bu ikki holatda ham "qo'shilgan sana" bugungi kun sifatida va
"kim qo'shgani" to'g'ri yozib qo'yiladi - endi faqat joriy oy uchun (agar hali to'lov kiritilmagan bo'lsa)
odatdagidek 1 oylik qarzdorlik ko'rinadi, ortiqcha emas.

## O'qituvchi o'zi joylashuv+selfi orqali davomat olishi (har bir xodim uchun avtomatik)

Direktor HR bo'limida o'qituvchini tahrirlashda uning sifatli namuna rasmini yuklab qo'yadi. Alohida
yoqish/o'chirish tugmasi yo'q - namuna rasm yuklangan zahoti, shu xodim uchun bu funksiya avtomatik
ishga tushadi. Shundan keyin, o'sha o'qituvchi o'zining guruhiga davomat olishga kirganda, avval
"📍 Men keldim" ekrani chiqadi: u o'z selfisini oladi va tugmani bosadi - server ikkita narsani tekshiradi:

1. **Joylashuv** - telefon GPS'i orqali yuborilgan koordinata guruh biriktirilgan filialning xaritadan
   belgilangan nuqtasidan qancha uzoqligini hisoblaydi (`CHECKIN_RADIUS_M` - standart 300 metr). Uzoq bo'lsa
   rad etiladi. Agar filialning joylashuvi hali belgilanmagan bo'lsa - bu tekshiruv o'tkazib yuboriladi
   (checkin baribir davom etadi, faqat masofa solishtirilmaydi).
2. **Yuz** - selfi Claude (AI)'ning ko'rish qobiliyati orqali direktor yuklagan namuna rasm(lar) bilan
   solishtiriladi. Boshqa odam bo'lsa yoki yuz aniq ko'rinmasa rad etiladi. *(Bu professional biometrik
   tizim emas - umumiy AI yordamida oddiy tekshiruv, lekin boshqa odam almashtirilgan holatni ushlab qolish
   uchun yetarli.)*

Ikkalasi ham o'tsagina shu kun shu guruh uchun davomat kiritish ochiladi ("Avval tasdiqlang" xabari bilan
bloklanadi, aks holda). Filial joylashuvi direktor tomonidan "Filiallar" bo'limida
belgilanadi (to'rt yo'l: filialda turib "📍 Men hozir shu filialdaman"; manzil bo'yicha qidirib, natijalardan
tanlash; Google/Yandex/2GIS havolasi yoki koordinatani qidiruv maydoniga qo'yish; xaritada nuqta bosish).
Direktor joylashuvni Telegram'da botga yuborsa ham bo'ladi (📎 → Joylashuv, yoki filialdagi odamdan
forward) - bot qaysi filialniki ekanini so'raydi va saqlaydi. Namuna rasmi hali yuklanmagan xodimlarga hech qanday ta'sir qilmaydi - ular avvalgidek
to'g'ridan-to'g'ri davomat kirita oladi (rasm yuklangandan keyingina "Men keldim" talab qilina boshlaydi).

### Qo'shimcha burchaklardan namuna rasm (aniqlikni oshirish uchun, ixtiyoriy)

Asosiy ("old tomondan") namuna rasmdan tashqari, direktor xohlasa, xuddi telefonda Face ID sozlashda
bo'lgani kabi, **chap** va **o'ng** tomondan ham qo'shimcha namuna rasm yuklab qo'yishi mumkin. Checkin
vaqtida o'qituvchining selfisi yuklangan barcha namuna rasmlarning har biriga alohida emas, balki
bittasiga mos kelsagina (ya'ni eng kamida bittasiga mos kelsa yetarli) tasdiqlanadi - bu turli
yorug'lik/burchakda olingan haqiqiy selfilarni bekorga rad etish holatlarini kamaytiradi. Bu rasmlar
ham ixtiyoriy - ularsiz ham, faqat asosiy rasm bilan, funksiya avvalgidek ishlayveradi.

**Diqqat (production uchun):** bu funksiya ishlashi uchun Render'da `ANTHROPIC_API_KEY` environment
o'zgaruvchisi o'rnatilishi kerak (bo'lmasa, checkin "sozlanmagan" xatosi bilan rad etiladi). Xohlasa,
`CHECKIN_RADIUS_M` orqali ruxsat etilgan masofani ham o'zgartirish mumkin (standart 300 metr).

### Checkin faqat dars kunida, Face ID darsdan 10 daqiqa oldin ochiladi

"Men keldim" faqat guruhning dars kuni qilinishi mumkin (guruhda dars kuni belgilanmagan bo'lsa -
cheklovsiz). Guruhning aniq dars vaqti belgilangan bo'lsa, Face ID (yuz tekshiruvi) xuddi telefonda
Face ID sozlashdagi kabi **dars boshlanishiga 10 daqiqa qolganda avtomatik ochiladi** - undan oldin
urinib ko'rsa, "Face ID hali ochilmagan. {dars vaqti} dagi darsingizdan 10 daqiqa oldin ochiladi - N
daqiqadan keyin qayta urinib ko'ring" xabari bilan rad etiladi. Ochilgandan keyin esa kun davomida
ochiq qoladi (kech qolgan bo'lsa ham checkin qilib qolish uchun). Face ID'dan o'tgan payt darsga
kirgan vaqt sifatida hisoblanadi:

- Dars boshlanishiga qadar yoki aynan dars vaqtida o'tsa - **o'z vaqtida**.
- Dars boshlangandan 10 daqiqagacha o'tsa (masalan dars 15:00 bo'lsa, 15:10gacha) - hali **o'z
  vaqtida** hisoblanadi, lekin kunlik hisobotda alohida (sariq) ko'rsatiladi.
- Dars boshlanganidan 10 daqiqadan ko'p o'tib Face ID'dan o'tsa - **kechikkan**.

Bundan tashqari:

- Dars boshlanishiga 10 daqiqa qolganda (Face ID aynan shu paytda ochilgani bilan bir vaqtda), agar
  o'qituvchi hali checkin qilmagan bo'lsa, botdan avtomatik eslatma keladi - unda Face ID qanday
  o'tilishi (avval 📍 Men keldim tugmasi bosiladi, joylashuv va selfi yuboriladi) va necha daqiqadan
  keyin kechikkan hisoblanishi ham yoziladi.
- Dars boshlanganidan 10 daqiqa o'tib ham checkin qilinmagan bo'lsa, admin/direktorga "🚨 {o'qituvchi} —
  {guruh} darsiga N daqiqa kechikdi" degan xabar yuboriladi.

Ikkalasi ham bir kun ichida bir marta yuboriladi (qayta-qayta yubormaydi). Bu faqat namuna rasmi
yuklangan xodimlarga tegishli - rasmi yo'q o'qituvchilarga ta'sir qilmaydi.

### Har kuni soat 20:00'da filial bo'yicha rang-kodlangan Face ID davomat hisoboti (PDF)

Har kuni soat 20:00'da (bir marta), namuna rasmi yuklangan (Face ID yoqilgan) har bir xodim bo'lgan
**har bir filial uchun alohida** PDF hisobot tuziladi va o'sha filialga tegishli admin(lar) va
direktorga yuboriladi. Hisobotda har bir xodimning bugungi har bir guruhi bo'yicha qatorida: ism,
guruh nomi, dars vaqti, Face ID'dan aynan qaysi vaqtda o'tgani va fon rangi orqali holati ko'rsatiladi:

- 🟩 **Yashil** - o'z vaqtida (dars boshlanishiga qadar) Face ID'dan o'tgan.
- 🟨 **Sariq** - dars boshlanganidan keyin, lekin 10 daqiqa ichida o'tgan (masalan dars 15:00 bo'lsa,
  15:00-15:10 oralig'ida).
- 🟥 **Qizil** - 10 daqiqadan ko'p kech qolib o'tgan yoki umuman Face ID'dan o'tmagan (kelmagan).
- ⬜ **Kulrang** - hisobot paytida dars vaqti hali kelmagan (masalan 20:30 dagi dars).

**Kuniga bitta Face ID yetarli**: o'qituvchining shu filialda bir kunda bir nechta guruhi bo'lsa, birinchi
kelgan vaqti hamma guruhlariga hisoblanadi (15:00 darsiga 14:55 da o'tgan bo'lsa, 17:00 darsi ham yashil).
Faqat boshqa filialda o'tgan bo'lsa, "Boshqa filialda o'tgan" deb ko'rsatiladi.

### Alohida "O'zimni davomat qilish" bo'limi

Yuqoridagi "Men keldim" ekrani biror guruhning davomat sahifasiga kirilganda chiqadi. Bundan tashqari,
namuna rasmi yuklangan har bir xodim uchun pastki menyuda alohida **"📍 O'zim"** bo'limi ham
chiqadi - bu yerda o'qituvchi biror guruhni ochmasdan, to'g'ridan-to'g'ri:

1. Qaysi **filialga** kelganini tanlaydi (ro'yxatda faqat o'zi dars beradigan filiallar chiqadi; agar
   bitta filialda dars bersa, u avtomatik tanlanadi),
2. "📷 Selfi olish" orqali rasmga tushadi,
3. "📍 Davomatni olish" tugmasini bosadi - joylashuvi (agar filial joylashuvi belgilangan bo'lsa) va yuzi
   yuqoridagi kabi tekshiriladi.

Muvaffaqiyatli bo'lsa, bu bitta harakat **o'sha kungi barcha guruhlari** uchun "Men keldim" talabini
birdaniga qondiradi (har bir guruhga alohida kirib checkin qilish shart emas) - shundan keyin istalgan
guruhida to'g'ridan-to'g'ri davomat olishi mumkin. Bu bo'lim faqat o'qituvchining o'ziga tegishli -
yordamchilar (assistentlar) uning o'rniga bu orqali davomat qila olmaydi.

### Direktor/admin o'zi dars bersa

Agar direktor yoki admin o'zi ham biror guruhga o'qituvchi sifatida biriktirilgan bo'lsa ("Xodimlar"
bo'limida u ham o'qituvchilar ro'yxatida ko'rinadi), unga ham xuddi oddiy o'qituvchidek "📍 Men keldim"
va alohida "📍 O'zim" bo'limi orqali o'zini tasdiqlash imkoniyati beriladi - buning uchun uning (yoki
boshqa direktorning) "Xodimlar" bo'limida o'zining nomiga namuna rasm yuklashi kifoya, boshqa hech qanday
tugma bosish shart emas. Bu faqat uning rolidan qat'i nazar, aynan o'sha guruhning biriktirilgan
o'qituvchisi bo'lgandagina ishlaydi (yordamchilar bunda ham istisno).

### Xodimlar davomati hisoboti

"Xodimlar" bo'limida direktor/admin uchun **"📅 Xodimlar davomati"** tugmasi chiqadi - bu yerda namuna
rasmi yuklangan har bir xodim (o'qituvchi, shuningdek o'zi dars beradigan direktor/admin) uchun oylik
hisobot ko'rsatiladi: necha dars kuni kutilgan edi, nechtasida o'z vaqtida keldi (✅), nechtasida
kech qoldi (🕒), nechtasida umuman kelmadi (❌) va umumiy davomat foizi. Oy chipslari orqali oxirgi 6 oy
orasida tanlash mumkin. Xodim ustiga bosilsa, o'sha oydagi har bir dars kuni bo'yicha kun-kun tafsilot
ochiladi.

Agar o'qituvchi (yoki shu tarzda dars beradigan direktor/admin) dars vaqti boshlangandan keyin 1 soat
o'tib ham "Men keldim" qilmasa, tizim avtomatik ravishda o'sha kunni "kelmagan" (❌) deb belgilaydi -
lekin agar o'qituvchi shundan keyin ham chinakamiga kelib checkin qilsa, bu "kelmagan" belgisi haqiqiy
checkin bilan almashtiriladi (kech qolgan, ammo kelgan hisoblanadi). Faqat o'tgan (tugagan) kunlar
hisoblanadi - bugungi kun hali tugamagani uchun hisobotga kiritilmaydi.
