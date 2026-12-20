<p align="center">
  <img src="assets/screenshots/rasd_logo.png" width="128" alt="RASD — رصد">
</p>

<h1 align="center">RASD — رصد</h1>

<p align="center">
  <img src="https://img.shields.io/badge/Version-v1.0.0-10B981?style=for-the-badge" alt="Version v1.0.0">
  <img src="https://img.shields.io/badge/Core-Rust%20%2B%20Tauri%20v2-06B6D4?style=for-the-badge" alt="Rust + Tauri v2">
  <img src="https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0091EA?style=for-the-badge" alt="Windows 10 / 11">
  <img src="https://img.shields.io/badge/Language-Arabic%20%2F%20English-F59E0B?style=for-the-badge" alt="Arabic / English">
  <img src="https://img.shields.io/badge/Mode-Offline--First-10B981?style=for-the-badge" alt="Offline-First">
</p>

<h3 align="center">مركز قيادة المكتب الفني — مبني بالكامل بـ Rust + Tauri v2 لأداء فائق، سرعة فورية، وخصوصية كاملة على جهازك.</h3>

<p align="center">
  <a href="https://github.com/engamrhesham2002-cell/Rasd/releases/latest">
    <img src="https://img.shields.io/badge/%E2%AC%87%20Download%20v1.0.0%20(RasdSetup.exe)-10B981?style=for-the-badge" alt="Download Rasd v1.0.0">
  </a>
</p>

> [!IMPORTANT]
> **إعلان الإصدار الجديد (`v1.0.0`):** تمت إعادة بناء **رصد (RASD)** بالكامل وتحويل لغة البرمجة إلى **Rust + Tauri v2**.
> النسخة الجديدة أسرع بشكل جذري، أخف في استهلاك الذاكرة، وتضم محرك CAD تفاعلي يدعم +1M كيان و +21 Layout، مع **توافق 100% مع بيانات إصدار Python `v0.46.5`** بدون أي فقدان لبياناتك أو إعداداتك.

<p align="center">
  <a href="#features"><b>المميزات</b></a>
  &nbsp;·&nbsp;
  <a href="#cad"><b>محرك الـ CAD</b></a>
  &nbsp;·&nbsp;
  <a href="#screenshots"><b>لقطات الشاشة</b></a>
  &nbsp;·&nbsp;
  <a href="#download"><b>التحميل والتثبيت</b></a>
  &nbsp;·&nbsp;
  <a href="#build"><b>البناء من المصدر</b></a>
  &nbsp;·&nbsp;
  <a href="#developer"><b>المطور</b></a>
</p>

<p align="center">
  <img src="assets/screenshots/home.png" alt="الشاشة الرئيسية لبرنامج رصد v1.0.0" width="100%">
</p>

---

<a id="features"></a>
## أبرز المميزات

- **نواة Rust + Tauri v2:** بدء تشغيل فوري، استهلاك ذاكرة منخفض، واجهة سلسة بدون تعليق، وعزل تام عن مجلد `Log` الخاص بمشاريعك (كل البيانات والكاش داخل `%LOCALAPPDATA%\Rasd\.rasd_data`).
- **مستكشف أعمدة ميلر (Miller Columns):** تصفح عميق بلا حد أقصى للمجلدات، مساحة سفلية دائمة للكليك يمين، رجوع سريع بالضغط في الفراغ، فلاتر بأيقونات واضحة لكل نوع ملف، ونظام وسوم ذكي.
- **معاينات مدمجة بدون برامج إضافية:**
  - **PDF مدمج (`pdfium.dll`)** جاهز داخل المثبّت بدون أي تنزيلات إضافية أو VC++ Redistributable.
  - **Excel Fast Grid** (`calamine`) و **Word Fast Text** ومتصفح أرشيف (`ZIP / RAR / 7Z`).
  - **مشغل فيديو** ببث Range سريع + نافذة معاينة عائمة تدعم **Minimize / Maximize / Restore**.
  - **العرض المرئي للـ Office** بدعم كامل للمسارات العربية والرموز (`Unicode`).
- **خريطة المشروع والعالم (`Spatial Log Map`) وشجرة العلاقات:** بناء خرائط 10,000+ ملف في أقل من ثانية مع كاش خلفي بموارد منخفضة وشجرة ملفات مرتبطة تفاعلية.
- **أيقونة ديناميكية تتغير مع الثيم:** شعار `RASD` البكسلي يتغير لونه تلقائياً في **النوافذ + شريط المهام + System Tray + اختصار سطح المكتب وقائمة ابدأ** فور تبديل الثيم.
- **ثيمات مزدوجة + لغتان + أمان:** 5 ثيمات مزدوجة (داكن/فاتح) + ثيم `Classic Matrix`، تبديل فوري بين العربية (`RTL`) والإنجليزية (`LTR`)، قفل كلمة مرور `PBKDF2-HMAC-SHA256`، نسخ احتياطي انتقائي، مهام يومية، **Google Calendar/Keep**، وطباعة سريعة `Quick Print`.

---

<a id="cad"></a>
## عارض AutoCAD التفاعلي (`DWG / DXF`)

مبني خصيصاً لطبيعة شغل **المكتب الفني واللاندسكيب**:

- **سرعة 60–120 FPS:** رسم على offscreen `sceneCanvas` مع **Sub-pixel culling** و **Color-batched rendering** و **Smart LOD** يعمل بسلاسة حتى على اللابتوبات الضعيفة.
- **دقة عالية للوحات الضخمة:** يدعم حتى **2.5 مليون كيان** (مختبر فعلياً على لوحات Masterplan تتجاوز **1,093,324 كيان** و **425 Layer**).
- **دعم +21–50 Layout (`Paper Space`):** مبدّل شيتات احترافي مع بحث فوري، عدّاد موقع (`6/22`)، أزرار تقليب `‹ / ›`، إسقاط `VIEWPORT` مع احترام الطبقات المجمّدة.
- **أداة قص وتصدير نافذة (`Window Export`):** اسحب نافذة على أي جزء من اللوحة وصدّره مباشرة كـ **Vector PDF** أو **Ultra-HD PNG** أو اطبعه، مع **OSNAP** (`END / MID / CEN` عبر `F3`) وقياسات المسافة والمساحة والمحيط.
- **تحويل مخفي بالكامل:** لا تظهر أي نوافذ CMD سوداء أثناء تحويل `DWG`، مع دعم كامل لأسماء المستخدمين والمسارات العربية والرموز (`GetShortPathNameW`).

<p align="center">
  <img src="assets/screenshots/cad_viewer.png" alt="عارض AutoCAD التفاعلي — AG AS BUILT MAIN ROAD.dwg" width="100%">
</p>

---

<a id="screenshots"></a>
## لقطات من الواجهة (`v1.0.0`)

<table>
  <tr>
    <td align="center" width="50%">
      <b>شاشة الترحيب وبداية التشغيل</b><br><br>
      <img src="assets/screenshots/welcome.png" alt="شاشة الترحيب v1.0.0" width="100%">
    </td>
    <td align="center" width="50%">
      <b>الثيمات المزدوجة والإعدادات</b><br><br>
      <img src="assets/screenshots/settings_themes.png" alt="الثيمات المزدوجة والإعدادات" width="100%">
    </td>
  </tr>
  <tr>
    <td align="center" colspan="2">
      <b>مشغّل الأوامر السريع (<code>Win+Space</code>)</b><br><br>
      <img src="assets/screenshots/launcher.png" alt="مشغّل الأوامر السريع Win+Space" width="85%">
    </td>
  </tr>
</table>

---

<a id="download"></a>
## التحميل والتثبيت (`Windows 10 / 11 — x64`)

1. افتح **[صفحة أحدث إصدار (`v1.0.0`)](https://github.com/engamrhesham2002-cell/Rasd/releases/latest)**:
   - **`RasdSetup.exe`** — المثبّت الرسمي (عربي / إنجليزي، للمستخدم الحالي أو كل المستخدمين، شامل `pdfium.dll` و WebView2 bootstrapper).
   - **`Rasd_v1.0.0_portable_x64.zip`** — نسخة محمولة جاهزة بدون تثبيت (`rasd.exe` + `pdfium.dll`).
   - **`SHA256SUMS.txt`** — بصمات التحقق من سلامة الملفات.
2. **ترقية آمنة من Python `v0.46.5`:** يتعرف الإصدار `v1.0.0` تلقائياً على قاعدة البيانات والإعدادات القديمة داخل `%LOCALAPPDATA%\Rasd\.rasd_data` دون لمس مجلد `Log`.
3. يدعم البرنامج **التحديث التلقائي الآمن** عبر GitHub Releases مع التحقق من بصمة `SHA-256`.

---

<a id="build"></a>
## البناء من المصدر

```powershell
npm ci
.\scripts\release.ps1 -Version 1.0.0
```

المخرجات تُحفظ تلقائياً داخل `release_artifacts\rasd-rust version 1.0\`.

*(نسخة Python القديمة محفوظة للأرشيف في فرع [`legacy-python-v0.46.5`](https://github.com/engamrhesham2002-cell/Rasd/tree/legacy-python-v0.46.5).)*

---

<a id="developer"></a>
## عن المطور

<table>
  <tr>
    <td width="96" align="center">
      <img src="assets/screenshots/rasd_logo.png" width="76" alt="RASD Logo">
    </td>
    <td>
      <b>م. عمرو هشام — Amr Hesham</b><br>
      مهندس زراعي مصري · المكتب الفني والتصميم<br>
      <a href="https://github.com/engamrhesham2002-cell">GitHub</a> ·
      <a href="https://www.linkedin.com/in/amr-hesham-mahmoud-zaki-06a786406/">LinkedIn</a> ·
      <a href="https://github.com/engamrhesham2002-cell/Rasd/releases">Releases</a>
    </td>
  </tr>
</table>

<p align="center">
  <b>RASD — رصد</b> · صُنع في مصر 🇪🇬 للمكاتب الفنية واللاندسكيب
</p>
