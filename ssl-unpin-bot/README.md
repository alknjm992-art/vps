# 🔒 ssl-unpin-bot — بوت تليجرام لقتل توقيع SSL

بوت تليجرام بيعدّل تطبيقات أندرويد عشان تتخطى **SSL Certificate Pinning** —
يعني التطبيق يبقى يثق في شهادات الـ CA اللي بتثبتها بنفسك
(Burp Suite / mitmproxy / Charles) وتقدر تشوف وتحلل الطلبات HTTPS.

المشروع ده تحويل لأداة
[skyf0l/adb-ssl-unpinning](https://github.com/skyf0l/adb-ssl-unpinning)
من سكريبت محلي محتاج موبايل موصول بـ USB، لبوت كامل بيشتغل على السيرفر:

| | الأداة الأصلية | البوت ده |
|---|---|---|
| الإدخال | موبايل موصول ADB | ملف APK على تليجرام |
| الإخراج | تثبيت مباشر على الموبايل | APK معدّيل وموقّع يرجعلك على تليجرام |
| محتاج روت؟ | لأ | لأ |
| محتاج ADB؟ | أيوه | لأ |

> ⚠️ **تنبيه:** للأغراض الأمنية التعليمية والاختبارات المخوّلة فقط
> (Penetration Testing على تطبيقات تملكها أو عندك إذن رسمي باختبارها).
> استخدم الأداة بمسؤوليتك.

---

## 🚀 التشغيل

### 1) اعمل بوت على تليجرام

1. كلّم [@BotFather](https://t.me/BotFather)
2. ابعت `/newbot` واختار اسم ومعرّف
3. هيعطيك **توكن** زي `123456789:AAF...` — انسخه

### 2) شغّل البوت على السيرفر

```bash
cd ssl-unpin-bot

# المتطلبات (Python 3.9+)
pip install -r requirements.txt
# ملحوظة: لو مفيش Java على السيرفر، باكدج jdk4py في الrequirements بيجيبها تلقائيًا

# التوكن
export BOT_TOKEN=123456789:AAF...

# تشغيل
python3 bot.py
```

### أو بالـ Docker (أسهل طريقة)

```bash
docker build -t ssl-unpin-bot .

docker run -d --name ssl-unpin-bot --restart unless-stopped \
  -e BOT_TOKEN=123456789:AAF... \
  ssl-unpin-bot
```

### أو كخدمة systemd (تشغيل دائم على الـ VPS)

```ini
# /etc/systemd/system/ssl-unpin-bot.service
[Unit]
Description=SSL Unpinning Telegram Bot
After=network-online.target

[Service]
WorkingDirectory=/opt/ssl-unpin-bot
Environment=BOT_TOKEN=ضع_التوكن_هنا
ExecStart=/usr/bin/python3 bot.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now ssl-unpin-bot
```

---

## 🖥️ التشغيل على VPS صغير (1GB RAM / 3GB تخزين)

البوت خفيف، بس أداة apktool شغالة على Java — والجافا بتحب الرام.
على سيرفر برام 1 جيجا اعمل الترتيب ده:

### 1) فعّل Swap (أهم خطوة — بتمنع السيرفر من الوقوع)

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
# تأكيد:
free -h
```

### 2) ثبّت المتطلبات (Java من apt أخف من jdk4py على القرص)

```bash
sudo apt update
sudo apt install -y python3-venv default-jre-headless
```

### 3) نزّل المشروع وشغّل

```bash
git clone -b arena/01a02ed4-vps https://github.com/alknjm992-art/vps.git
cd vps/ssl-unpin-bot

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

export BOT_TOKEN=التوكن_من_BotFather
python3 bot.py
```

### 4) خلّيه شغال دايماً (systemd)

```bash
sudo tee /etc/systemd/system/ssl-unpin-bot.service << 'EOF'
[Unit]
Description=SSL Unpinning Telegram Bot
After=network-online.target

[Service]
User=ضع_اليوزر_بتاعك
WorkingDirectory=/home/ضع_اليوزر/vps/ssl-unpin-bot
Environment=BOT_TOKEN=ضع_التوكن_هنا
Environment=JAVA_OPTS=-Xms64m -Xmx512m
ExecStart=/home/ضع_اليوزر/vps/ssl-unpin-bot/venv/bin/python3 bot.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now ssl-unpin-bot
sudo journalctl -u ssl-unpin-bot -f   # متابعة اللوجات
```

### ملاحظات الذاكرة

| الإعداد | القيمة | ليه |
|---|---|---|
| `JAVA_OPTS` (افتراضي) | `-Xmx512m` | سقف رام جافا 512MB — آمن مع 1GB + swap |
| `MAX_JOBS` (افتراضي) | `1` | طلب واحد فقط في نفس الوقت عشان الرام متتملّاش |
| حجم APK | ≤ 20MB | حد تليجرام، وده كمان بيخلي المعالجة خفيفة (الـ dex مش بيفك أصلاً) |

الاستهلاك التقريبي: البوت نفسه ~60MB رام + جافا حتى 512MB وقت المعالجة بس.
التخزين: المشروع 22MB + بايثون/جافا ~300MB — يعني 3GB أكتر من كفاية 👌
(والبوت بينضف الملفات المؤقتة بعد كل طلب تلقائيًا).

---

## 📱 طريقة الاستخدام

1. افتح البوت على تليجرام وابعت `/start`
2. **ابعت ملف الـ APK** كمستند (Document)
   - التطبيقات المتقسّمة (App Bundle): ابعت ملف `zip`/`apks`/`xapk` فيه كل الـ APKs
3. استنى دقيقة – دقيقتين (الفك والبناء والتوقيع)
4. هيرجعلك ملف `_patched.apk` موقّع وجاهز

### بعد ما تستلم الملف

1. **احذف التطبيق الأصلي** من الموبايل (التوقيع مختلف، مش هيتثبت فوقه)
2. ثبّت الملف المعدّيل
3. ثبّت شهادة الـ CA بتاعتك:
   - الإعدادات ← الأمان ← المزيد ← التشفير وبيانات الاعتماد ← **تثبيت شهادة** ← شهادة CA
4. ثبّت Burp Suite / mitmproxy على جهازك ووجّه بروكسي الموبايل له
5. افتح التطبيق — اتعمل! الترافيك HTTPS ظاهر عندك دلوقتي 🔓

> 💡 التطبيقات المتقسّمة: ثبّت الـ ZIP الناتج بأداة
> [SAI](https://github.com/Aefyr/SAI) أو `adb install-multiple *.apk`

---

## ⚙️ متغيرات البيئة

| المتغير | افتراضي | الوصف |
|---|---|---|
| `BOT_TOKEN` | — | توكن البوت من BotFather (**إجباري**) |
| `MAX_JOBS` | `1` | عدد الطلبات المتعالجة في نفس الوقت |
| `JAVA_BIN` | تلقائي | مسار `java` لو مش على PATH |

## 📐 حدود معروفة

- **حجم الملف: 20MB بحد أقصى** للتحميل (حد Telegram Bot API للتنزيل)
- **حجم الناتج: 50MB بحد أقصى** للرفع
- لو التطبيق بيتحقق من التوقيع من السيرفر (SafetyNet/Play Integrity)،
  التطبيق المعدّيل ممكن يرفض يشتغل — ده خارج نطاق الأداة
- البوت بيقتل الـ pinning المبني على network security config؛
  التطبيقات اللي بتستخدم pinning يدوي داخل الكود (OkHttp CertPinner مثلاً)
  محتاجة Frida كمان — شوف [httptoolkit/frida-android-unpinning](https://github.com/httptoolkit/frida-android-unpinning)

## 🗂️ الملفات

| الملف | الوصف |
|---|---|
| `bot.py` | البوت نفسه (تليجرام) |
| `patcher.py` | منطق التعديل — تفكيك، تعديل، بناء، توقيع (له CLI خاص كمان) |
| `adb-ssl-unpinning.py` | السكريبت الأصلي (للمرجعية — بيحتاج ADB) |
| `apktool_2.6.1.jar` | apktool — فك وبناء الـ APK |
| `uber-apk-signer-1.2.1.jar` | أداة التوقيع والـ zipalign |

استخدام `patcher.py` لوحده بدون تليجرام:

```bash
python3 patcher.py app.apk              # تطبيق ملف واحد
python3 patcher.py base.apk split1.apk  # تطبيق متقسّم
```

## 🙏 الشكر

- [skyf0l/adb-ssl-unpinning](https://github.com/skyf0l/adb-ssl-unpinning) — الأداة الأصلية
- [ApkTool](https://apktool.org) بواسطة iBotPeaches
- [uber-apk-signer](https://github.com/patrickfav/uber-apk-signer) بواسطة patrickfav
