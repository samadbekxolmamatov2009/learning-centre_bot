# AI bo'yicha rejalar

Kelishilgan, lekin hali qilinmagan. Tartibi - tavsiya etilgan navbat.

## 1. Ketib qolishi mumkin bo'lgan o'quvchilar
Davomati tushgan, to'lovi kechikkan yoki nazorat natijasi pasaygan o'quvchilar haftada bir marta direktorga
ro'yxat bo'lib keladi. Kimligini bot aniq qoidalar bilan topadi, AI sababini qisqa yozib, ota-onaga xabar tayyorlaydi.
Xabar faqat odam tasdiqlagandan keyin ketadi. `bot/hisobot.py` dagi hisobotlardan foydalanadi. Qiyinligi: o'rtacha.

## 2. Ota-onaga oylik xulosa
Davomat va nazorat natijalaridan 3-4 gaplik shaxsiy xabar. Faqat botga ulangan ota-onalarga boradi. Qiyinligi: oson.

## 3. Davomat va nazorat natijasini matn yoki rasmdan kiritish
O'qituvchi "Ali va Vali kelmadi" deb yozadi yoki baholar ro'yxatini rasmga oladi, AI to'ldiradi, o'qituvchi
tasdiqlaydi. AI kassirning (`bot/kassir.py`) ism topish va tasdiqlash qismlari ishlatiladi. Qiyinligi: oson/o'rtacha.

## 4. Yangi mijozlarga javob beruvchi AI
Narx, dars vaqti va manzil haqidagi savollarga faqat direktor kiritgan ma'lumotdan javob beradi, odamni Lidlarga
yozib qo'yadi. Qiyinligi: qiyinroq.

## Qoidalar
- To'lovni o'chirish, oylikni o'zgartirish va ommaviy xabar: AI faqat tayyorlaydi, tasdiqlashni doim odam bosadi.
- AI'ga faqat kerakli ma'lumot yuboriladi.
