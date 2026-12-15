# Mimari Atölyesi 1.0.7

Mimari Atölyesi, Teknik İster Dokümanı’ndan (TİD) düzenlenebilir bir sistem mimarisi taslağı oluşturur. Sistem mühendisleri, entegrasyon ve test ekipleri şemayı, ilgili isterleri ve inceleme bulgularını aynı çalışma alanında değerlendirebilir.

- **Şema oluşturma ve düzenleme.** TİD’de tarif edilen bileşenleri, arayüzleri ve bağlantıları çıkarın. Şema öğelerini ekleyin, düzenleyin veya kaldırın.
- **Kaynak izlenebilirliği.** Bir şema öğesinden ilgili TİD maddesine, kaynak maddeden de ilişkili şema öğelerine gidin.
- **Teknik inceleme ve asistan.** Olası eksikleri, belirsizlikleri ve tutarsızlıkları inceleyin. Seçili bir ister veya şema öğesi hakkında soru sorun ve değişiklik önerisi isteyin.
- **Mühendis onayı ve geçmiş.** Şema ve TİD değişikliklerini önceki hâlleriyle karşılaştırıp onaylayın. Varsayımları gerekçeleriyle değerlendirin ve çalışma geçmişini saklayın.

## Windows kurulumu

**Taşınabilir 1.0.7 paketi.** Windows x64 için ZIP arşivinin tamamını yazılabilir bir klasöre çıkarıp `MimariAtolyesi.exe` dosyasını açın. `runtime` klasörünü EXE ile birlikte tutun. [Kullanım kılavuzu](packaging/Kullanim-Kilavuzu-1.0.7.html) arşivde de bulunur. Veri ve çıktı klasörleri bu sürümde `runtime` altındadır. İsteğe bağlı SVG üretimi için Graphviz ayrıca gerekir.

**Paket üretimi.** Temiz kaynak kopyasında Python 3.12, uv ve Go kurulu geliştirme ortamından `python packaging/build.py` çalıştırın. Dağıtımdan önce Windows üzerinde çevrimdışı örneği ve onaylı model bağlantısını sınayın.

### Kaynaktan çalıştırma

Windows’ta doğrulanan Python sürümü **3.12**’dir. Git ile aşağıdaki sürüm dalını indirin. Uygulamayı kullanmak için gerekli arayüz derlemesi depoda bulunur.

```powershell
git clone --branch feature/interactive-engineering-workspace https://github.com/birisi362-collab/SystemAnalysis.git
cd SystemAnalysis
py -3.12 -m venv .venv-workbench
.\.venv-workbench\Scripts\python.exe -m pip install -r requirements-workbench.txt
.\run_app.bat
```

`py` komutu bulunamazsa sanal ortamı kurulu Python 3.12’nin tam yoluyla oluşturun. Sonraki açılışlarda `run_app.bat` dosyasını çalıştırın. Arayüz varsayılan olarak [http://127.0.0.1:8766](http://127.0.0.1:8766) adresinde açılır. Uygulamayı kapatmak için başlatma terminalinde **Ctrl+C** kullanın.

Varsayılan port doluysa aynı klasörden farklı bir port seçebilirsiniz.

```powershell
.\.venv-workbench\Scripts\python.exe run_workbench.py --port 8769
```

### Model seçimi

- **Kurum içi model.** Üst çubuktaki **Model Ayarları** bölümünde ilgili iç ağ profilini seçin. Kurumunuzun verdiği model adını ve API taban adresini, servis gerektiriyorsa API anahtarını girin.
- **API anahtarıyla kullanım.** Anahtarı **Model Ayarları** ekranına girebilirsiniz. Bu anahtar açık sayfanın oturumunda tutulur. Kalıcı yerel ayar için `.env.example` dosyasını `.env` adıyla kopyalayıp ilgili sağlayıcı anahtarını doldurun. Ortak `LLM_MODEL` ve `LLM_BASE_URL` değişkenleri tanımlandığında profil varsayılanlarını geçersiz kılar.
- **Çevrimdışı örnek.** **Belge aç → Belge seçenekleri → Örnek verilerle çevrimdışı dene → Analizi başlat** ile hazır örnek üzerinden şema ve çalışma alanını deneyin. Bu akış model servisine bağlanmadan çalışır.

Canlı analiz ve sohbet, kaynak metni ve ilgili proje içeriğini seçtiğiniz model servisine gönderir. Kurum belgelerini kurumunuzun o belge için onayladığı servisle işleyin.

## Çalışma akışı

1. **Belgeyi açın ve taslağı oluşturun.** **Belge aç** ile TXT, DOCX veya metin içeren PDF seçin, model profilini belirleyin ve **Analizi başlat** düğmesine basın. İlk şemanın ardından otomatik inceleme de istiyorsanız **İlk mimariden sonra ikinci tur değerlendirme yap** kutusunu işaretleyin.
2. **Şemayı ve dayanakları inceleyin.** **Şema** sekmesinde bileşenleri ve bağlantıları seçin. İlgili kaynak alıntılarını ve öğe ayrıntılarını inceleyin. Yeni öğe ekleyebilir, bağlantı yönlerini düzenleyebilir ve yerleşimi değiştirebilirsiniz.
3. **TİD çalışma sürümünü düzenleyin.** **TİD** sekmesinde maddeleri arayın veya bölümlere göre gezin. Maddeleri düzenleyin ya da **Şemaya göre güncelleme öner** ile asistandan bir taslak isteyin. Orijinal belge korunur. Çalışma sürümünü Word veya TXT olarak dışa aktarabilirsiniz.
4. **Varsayımları ve bulguları değerlendirin.** **Varsayımlar** sekmesinde varsayımları gerekçenizle kabul veya reddedin. **Öneriler ve notlar** bölümünde bulguları inceleyip kendi notlarınızı ekleyin. Bağlı teknik dayanak değişirse ilgili karar yeniden incelemeye açılabilir ve önceki gerekçe geçmişte kalır.
5. **Asistanla çalışın ve değişiklikleri önizleyin.** Bir TİD maddesi veya şema öğesi seçip sohbeti açtığınızda seçiminiz asistan için bağlam olur. **Gönder** ile soru sorun, **Değişiklik öner** ile düzenleme paketi isteyin. Önizlemede önceki ve önerilen hâli karşılaştırın, şema değişikliklerini **Şemada önizle** ile görün, etkilenen varsayımları inceleyin ve **Değişiklikleri uygula** ile onaylayın. Her öneri için modele tek istek gönderilir. Yalnızca kutuların konumu değiştiğinde aynı öneriyi güncel yerleşimde önizleyebilirsiniz. Bağlantısız birim için önizlemede “Taslağa bağlantı ekle” seçeneğini kullanın. Önizleme oluşmazsa “Modeli beklemeden bağlantı tasarla” ile mevcut veya yeni bir birimi bağlayabilirsiniz. Göndereni ve alıcıyı seçin, ardından “Bağlantıyla önizle” ile sonucu kontrol edin.
6. **Güncel tasarımı yeniden inceletin.** **Yeni değerlendirme** güncel şemayı, çalışma TİD’ini ve mühendis kararlarını kullanarak yeni bulgular üretir. Bulgular öneri listesine eklenir. Önceki düzenlemelere ve karar gerekçelerine **Geçmiş** üzerinden ulaşabilir, değişiklikleri geri alabilir veya yineleyebilirsiniz.

Model çıktısı bir mühendislik taslağıdır. Kaynak alıntısı ve bağlantı ucu kontrolleri kayıtların tutarlılığını denetler. Teknik doğruluğu mühendis değerlendirir.

## Model süreleri ve yarım kalan işler

**Model Ayarları → Gelişmiş model ayarları** bölümünde çıktı token sınırı ve süre sınırları düzenlenir. Token sınırı modelin üretebileceği yanıt bütçesidir. Seçilen servis kendi bağlam, çıktı, kota ve ağ geçidi sınırlarını uygulayabilir.

- **İlk mimari.** Uygun profillerde kısa belgeler bütün olarak gönderilir. Daha uzun belgelerde veya yanıt sınırına ulaşıldığında kaynak grupları üzerinden çıkarım yapılabilir. Uygulama devam kaydı oluşturduysa aynı belge ve profille **İlk mimariye devam et** seçilebilir.
- **Yeniden değerlendirme.** Küçük tasarımlar tek istekte incelenebilir. Daha büyük tasarımlarda değerlendirme birden fazla bölümde yürütülebilir. İncelenemeyen bölümler veya tamamlanamayan çapraz inceleme sonuçta belirtilir. **Eksik bölümleri yeniden dene** mevcut geçerli sonuçları kullanarak kalan işleri sürdürür. Tasarım değiştiyse **Yeni değerlendirme** başlatın.
- **Ayrı süre sınırları.** Destekleyen iç ağ profillerinde ilk mimari için istek başına veri bekleme sınırı ve toplam analiz süresi ayrı verilir. Toplam analiz süresindeki `0` değeri uygulamadaki toplam süre sınırını kapatır. İstek başına süre ve sunucu sınırları geçerliliğini korur.
- **İptal ve yeniden bağlanma.** Aynı anda bir model işi çalışır. **Değerlendirmeyi durdur** yerel isteği keser ve tamamlanan sonuçları korur. Ağ bağlantısı kesildiğinde arayüz aynı işin durumunu yeniden okumayı dener.

## Sorun giderme

İlk analiz ve yeniden değerlendirmede **Değerlendirme ayrıntıları**, asistan sohbetinde **İstek ayrıntıları** bölümünü açın. HTTP durumunu, sağlayıcının bildirdiği hata kodunu ve istek kimliğini, süreyi ve varsa token kullanımını burada görebilirsiniz. Ayrıntıları JSON olarak indirebilirsiniz.

- **Yerel uygulama açılmıyor veya bağlantı kesildi.** Başlatma terminalindeki hatayı kontrol edin. Uygulama durduysa `run_app.bat` ile yeniden açın. Python güvenli bağlantı kontrolü başarısızsa yukarıdaki Python 3.12 ve `.venv-workbench` kurulumunu tamamlayın.
- **Kurum içi HTTPS bağlantısında sertifika hatası.** Windows’ta uygulama sistemin güvenilir sertifika deposunu kullanır. Kurumunuz özel bir PEM sertifika paketi sağladıysa `.env` içinde örneğin `LLM_CA_BUNDLE=C:\certs\company-ca-bundle.pem` tanımlayın ve uygulamayı yeniden başlatın.
- **HTTP 401, 403 veya 429.** Sırasıyla anahtarı, seçili modele erişim yetkisini ya da sağlayıcının istek ve kota sınırlarını kontrol edin.
- **HTTP 504 veya süre aşımı.** Teşhis ekranındaki HTTP durumunu ve süreyi kontrol edin. Sunucu ekibi, varsa istek kimliğiyle ağ geçidi ve model günlüklerini eşleştirebilir. Yerel süreyi artırmak servis tarafındaki süre sınırını değiştirmez.
- **Yanıt kesildi veya model görünür içerik üretemedi.** Teşhis kaydındaki bitiş nedenini ve varsa token kullanımını inceleyin. Çıktı sınırına ulaşıldıysa model profilini veya çıktı bütçesini değerlendirin. Düşünme bütçesi sorunu için kullanılan servisin desteklediği model ayarlarını kontrol edin. Servis destekliyorsa sohbet için **Sohbet yanıtını akışla al (SSE)** seçeneğini açıp teşhiste ilk görünür metnin ne zaman geldiğine bakabilirsiniz.
- **Taranmış PDF’de metin okunamadı.** Dokümanın metin içeren PDF, DOCX veya TXT sürümünü kullanın.

## Kayıt, dışa aktarma ve güncelleme

Projeler ve mühendis değişiklikleri varsayılan olarak `workbench_data/reviews.sqlite3` içinde tutulur. Analiz dosyaları `outputs/` klasörüne yazılır. Rapor ve Mermaid şeması dosya olarak üretilir. SVG çıktısı için Graphviz’in `dot` komutu, etkileşimli arayüz için hazır web derlemesi kullanılır.

**Çalışmayı dışa aktar** ile güncel şemayı, TİD çalışma sürümünü, varsayımları, sohbeti, kararları ve değişiklik geçmişini içeren bir ZIP paketi alın. Başka bir kurulumda **Belge aç** ile paketi açarak devam edebilirsiniz. Tüm yerel çalışma arşivini yedeklemek için uygulamayı kapatıp `workbench_data/` klasörünü kopyalayın. Ham analiz kayıtlarını saklamak için `outputs/` klasörünü de yedekleyin.

Çalışma paketleri ve analiz dosyaları belge içeriği barındırabilir. Depo değişikliklerine `.env`, yerel çalışma klasörleri ve kullanıcı çıktılarını eklemeyin.

Güncelleme için açık uygulama terminalini **Ctrl+C** ile durdurun. Yukarıdaki sürüm dalını izleyen proje klasöründe aşağıdaki komutları çalıştırın.

```powershell
git pull --ff-only
.\.venv-workbench\Scripts\python.exe -m pip install -r requirements-workbench.txt
.\run_app.bat
```

## Test ve arayüz derleme

Windows’ta Python testlerini `run_tests.bat` ile çalıştırabilirsiniz. Arayüz kaynaklarını değiştiriyorsanız Node.js ve npm ile `web` klasöründe şu adımları çalıştırın.

```powershell
cd web
npm ci
node --test tests/*.test.js
npm run build
```

Uygulama `web/dist` derlemesini sunar. Arayüzü güncelledikten sonra tarayıcıyı yenileyin. Python kodu değiştiğinde uygulamayı yeniden başlatın.
