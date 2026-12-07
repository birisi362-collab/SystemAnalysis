# Değerlendirme ve teşhis

Yeni değerlendirme, mühendis tasarımını ve kararlarını değiştirmez. Kullanılabilir bulgular öneri listesine eklenir; şema değişiklikleri ancak mühendis önizleyip uyguladığında gerçekleşir.

## Kullanım

1. **Yeni değerlendirme** ile başlatın. Çıktı sınırı profil ayarlarından gelir. Değeri Model Ayarları bölümünden değiştirebilirsiniz.
2. Sonuç mesajındaki **Değerlendirme ayrıntıları** düğmesini açın. Bölüm durumlarını, bulgu reddetme nedenlerini, her çağrının token kullanımını ve sağlayıcı açıklamasını burada görebilirsiniz.
3. Kısmi sonuçta **Eksik bölümleri yeniden dene** yalnızca tamamlanamayan veya kullanılamayan çıktı üreten bölümleri tekrar işler. Önceki geçerli bulgular korunur. Şema değişmişse bu seçenek eski incelemeyi sürdürmez; **Yeni değerlendirme** gerekir.
4. **Teşhis kaydını indir** ayrıntılı JSON kaydını verir. Eski kayıtların tutulmamış hata mesajları geriye dönük çıkarılamaz.
5. Çalışırken geçen süreyi, tamamlanan bölüm sayısını ve toplam süre sınırını izleyebilirsiniz. **Değerlendirmeyi durdur** devam eden yerel isteği keser; tamamlanan bölüm sonuçlarını ve kalan işleri saklar. Henüz bitmemiş model yanıtı sonuç sayılmaz. Sağlayıcı tarafında üretimin veya ücretlendirmenin durduğu garanti edilmez.
6. Bağlantı kesilirse arayüz bunu açıkça belirtir, ilerleme göstergesini durdurur ve aynı işin durumuna yeniden bağlanmayı dener. Yeni değerlendirmeyi kendiliğinden başlatmaz. `run_app.bat` ile servisi açtıktan sonra yarım kalan değerlendirmeye **Eksik bölümleri yeniden dene** ile devam edebilirsiniz.

## Başarısız model çağrısını inceleme

Sohbette ilgili mesajın altındaki **İstek ayrıntıları** düğmesini, ilk analiz veya yeniden değerlendirmede **Değerlendirme ayrıntıları** düğmesini açın. Bu alan işlem sürerken yenilenir; hata, süre aşımı ve iptal sonrasında da saklanır. **Teşhis kaydını indir (JSON)** ile aynı kayıt indirilebilir.

Her HTTP denemesi için model/servis adresi, başlangıç zamanı, geçen süre, girdi karakteri ve UTF-8 bayt sayısı, çıktı/süre sınırları, HTTP durum kodu, varsa sağlayıcı hata kodu ve açıklaması, sunucunun istek kimliği, bağlantı hata türü ve son bilinen aşama gösterilir. Yeniden denemeler ayrı kayıtlardır. Örneğin `20.01` sağlayıcı tarafından hata kodu alanında döndürülürse **Sağlayıcı hata kodu** olarak; 20,01 saniyelik süre ise süre alanında görünür. Bunların anlamı birbirinden çıkarılmaz. Sunucu istek kimliği, kurum içi model sunucusunun günlükleriyle eşleştirmeye yardımcı olur.

Token kullanımı hata yanıtında bildirilmişse de korunur. Sağlayıcı `usage` döndürmediyse **Sağlayıcı bildirmedi** yazılır ve bilinmeyen kullanım sıfır olarak gösterilmez. Bazı denemeler kullanım bildirmediyse toplamın eksik olduğu belirtilir. Akış sonundaki kullanım olayı bağlantı kesilirse ulaşmayabilir. Karakter ve bayt sayıları token tahmini değildir.

İç ağda uzun süren bir sohbeti teşhis ederken aynı TİD, soru ve model profiliyle yalnızca **Çıktı token sınırı** değerini örneğin 4.096 yapıp karşılaştırın. Bu değer yanıt bütçesidir ve TİD metnini kısaltmaz. Çalışan başka bir istemciyle karşılaştırırken tam servis adresini, model adını, çıktı sınırını ve yanıtın akışla alınıp alınmadığını kontrol edin.

**İstek ayrıntıları** altında HTTP başlıklarının ve tam yanıtın alınma süreleri ayrı gösterilir. HTTP `504`, ağ geçidinin üst sunucudan zamanında yanıt alamadığını bildirir. `TIME_BUDGET`, Atölye’nin toplam süre sınırına ulaştığını gösterir. Başlıklar ulaşmışsa HTTP durumu ve sağlayıcının döndürdüğü istek kimliği gövde yarım kalsa da kayıtta kalır. Sunucu ekibi bu kimliği veya istek başlangıç saatini kullanarak kuyruk, model işlemesi ve ağ geçidi sürelerini karşılaştırabilir.

### İç ağ sohbetinde akış ve düşünme bütçesi

- **Model Ayarları → Gelişmiş model ayarları → Sohbet yanıtını akışla al (SSE)** ile seçili profil için akışı açın. Sohbette `stream: true` gönderilir. **İstek ayrıntıları** ilk akış olayı, varsa ilk düşünme parçası ve ilk görünür metnin alınma sürelerini gösterir. Sohbet yanıtı akış tamamlanınca gösterilir. Sağlayıcı `stream_options` alanını reddediyorsa yerel profil JSON’una `"stream_include_usage": false` eklenebilir. Altyapı ekibi modelden ağ geçidine olayların ulaştığını ve Nginx’in bunları ara bellekte bekletmeden ilettiğini doğrulayabilir.
- `REASONING_EXHAUSTED` ve model bitiş nedeni `length` birlikte görülürse, model çıktı sınırında görünür metne geçememiştir. `include_reasoning: false` bazı servislerde yalnızca döndürülen düşünme alanını gizler. Sunucu ekibinden kullanılan model, servis ve sürüme uygun düşünme kontrolünü isteyin. Örneğin vLLM üzerinde uyumlu bir Qwen profili için yerel profil JSON’una `"chat_template_kwargs": {"enable_thinking": false}` eklenebilir. Destekli bir düşünme modeli için `"thinking_token_budget": 1024` başlangıç denemesi olabilir. `"reasoning_effort": "none"` yalnızca bunu destekleyen sunucu ve modellerde kullanılır. Bu alanlar servisle doğrulandıktan sonra ayrı ayrı denenmelidir.
- Önce kısa bir test sorusuyla `message.content` veya `delta.content` geldiğini doğrulayın. Ardından aynı profille tam TİD üzerinde deneyin. Düşünmeyi sınırlayamayan bir sunucuda kurum içi, doğrudan yanıt verebilen bir sohbet modeli ayrı profil olarak kullanılabilir.

Bağlantı alt işleminin aşama kayıtları ana uygulamaya aktarılır. Yerel iptal veya toplam süre sınırı alt işlemi kapatsa da o ana kadarki teşhis bilgisi korunur. Bu özetler istek metni, API anahtarı, HTTP yetkilendirme başlıkları veya gizli düşünme içeriğini içermez; hata açıklamalarında bilinen anahtarlar maskelenir. Önceki sürümlerde kaybolmuş bilgiler geriye dönük üretilemez.

## Davranış

- Bölüm başlığındaki **Kapsam: Bütün tasarım** incelemeye gönderilen kapsamı belirtir. **Yanıtta kabul edilmeyen sonuçlar var** ise model yanıtının kabul durumudur; tasarımın kısmen çalıştığı anlamına gelmez.
- Kaynak kontrolünden geçemeyen çıktılar varsa sonuç mesajı kabul edilen ve edilmeyen sayıları ayrı gösterir. **0 bulgu kabul edildi** tasarımda hata olmadığını kanıtlamaz. `QUOTE_MISMATCH`, alıntının kaynakta doğrulanamadığını belirtir; önerinin mühendislik önemini ölçmez.
- İlerleme satırındaki **bölümün yanıtı işlendi** sayacı, model yanıtının işlenmesini gösterir. Bazı bölümler incelenememişse veya çapraz inceleme eksikse sonuç mesajında bu durum ayrıca belirtilir. Yeniden deneme davranışı ve kaynak doğrulama kuralları korunur.

- Küçük tasarım tek istekte, büyük belge bölümler halinde incelenir. Bütün mimari her bölümde bağlam olarak bulunur. Bölümler arası çelişki ve arayüz ilişkileri ayrıca incelenir.
- Olağan kaynak kayıtları bölünmez. Çok uzun tek kayıtta 400 karakter örtüşme kullanılır; kaynak kimliği korunur ve alıntı özgün tam metinde kontrol edilir.
- `TRUNCATED` / `length`, çıktı bütçesinde kesilmeyi belirtir. Bölüm en fazla iki düzey küçültülür. Her değerlendirmede en fazla 8 bölüm çağrısı yapılır; kalan işler saklanır. Taşıma katmanındaki sınırlı HTTP yeniden denemeleri de toplam süre sınırına tabidir.
- **Toplam süre sınırı**, bütün model çağrılarını ve yeniden denemeleri birlikte sınırlar. Yeni belge açarken mimari çıkarımı ve ikinci inceleme aynı bütçeyi paylaşır. `TIME_BUDGET` durumunda tamamlanan bulgular korunur. Dosya okuma ve sonuçları diske yazma küçük ek süre oluşturabilir.
- İstek metni gereksiz JSON boşluklarından arındırılır; aynı kaynak alıntısı her şema öğesinde tekrar gönderilmez. Kaynakların tam metni ve öğelerin kaynak kimlikleri korunur. Tek kaynak grubuna sığan uygun boyuttaki tasarım, aynı içerikle iki kez değerlendirilmez.
- Kota, kimlik doğrulama, bağlantı veya zaman aşımı hatalarında diğer çağrılar durdurulur. Yerel zaman aşımında ve ağ geçidi HTTP 504 döndürdüğünde aynı istek otomatik tekrarlanmaz.
- Kaynakta bulunmayan alıntı, bilinmeyen kaynak/öğe kimliği ve biçimi bozuk bulgu diğer geçerli bulguları düşürmez. Sorunlu model çıktısı teşhis bölümünde ayrı tutulur. Bu, mühendisin çözmesi gereken bir kanıtlama görevi değildir.
- Desteklenen bulgunun değişiklik önerisi uygulanamıyorsa bulgu korunur, yürütülebilir öneri kaldırılır ve nedeni gösterilir. Alıntı veya kimlikler tahmin edilerek düzeltilmez.
- Eşdeğer kayıtlar yalnızca açıklama, önem, tür, kaynak/öğe ilişkileri ve önerileri eşleştiğinde birleştirilir. Farklı açıklamalar otomatik olarak aynı mühendislik konusu sayılmaz.
- Model yanıtı, HTTP sonucu, bitiş nedeni, kullanım ve hata konumu saklanır. API anahtarı ve gizli model düşünme metni teşhis kaydına yazılmaz.
- Uygulama kapanırsa o ana kadar tamamlanan bölüm sonuçları saklanır. Yeniden başlatınca kalan işler sürdürülebilir. Sonuç kaydetme sırasında tasarım değişmişse bulgular eski tasarıma otomatik eklenmez.

## Sınırlar

Parçalı inceleme, modelin mühendislik doğruluğunu garanti etmez. Çok büyük belgenin tamamı çapraz inceleme isteğine sığmazsa bağlantılı bileşenlerin kaynakları birlikte incelenir ve bütün belge çapraz incelemesinin eksik olduğu açıkça belirtilir. Küçültülmüş bir bölüm de sürekli kesiliyorsa çıktı bütçesi/düşünme kullanımına veya farklı model profiline bakılmalıdır. İlk mimari çıkarımının girdi ve çıktı sınırları ayrı bir aşamadır.

İlk belge analizinin ikinci aşaması da aynı değerlendirme akışını kullanır. Çıktı klasöründe `review_diagnostics.json`, `run_record.json` ve başlangıç mimarisi korunur.

## Windows bağlantı ortamı ve “Failed to fetch”

4 Ekim 2026'daki olayda servis günlüğünde `OPENSSL_Uplink ... no OPENSSL_Applink` bulundu. Eski `venv` içindeki Python 3.14.3 ortamında sertifika bağlamı oluşturmak aynı yerel çökmeyi üretti. Sunucu kapandığı için tarayıcı `Failed to fetch` gösteriyordu; bu olay token sınırından kaynaklanmıyordu. Bu bulgu burada kullanılan Python dağıtımı/ortamı içindir, bütün Python 3.14 kurulumlarına genellenmez.

Bu bilgisayarda Python 3.12.10 ile `.venv-workbench` kuruldu. Windows sisteminin güvenilir sertifika deposu `truststore` üzerinden kullanılıyor; HTTPS doğrulaması kapatılmıyor. Özel `ca_bundle` tanımlanmışsa o ayar korunuyor. Model bağlantısı ayrı bir alt işlemde çalışıyor; yerel SSL çökmesi artık sunucuyu kapatmak yerine `TLS_RUNTIME` olarak raporlanıyor. Diğer beklenmedik alt işlem kapanmaları `WORKER_EXIT` olur. Başlatıcı sunucuyu açmadan önce ayrı işlemde TLS ortamını denetler.

Başka bilgisayarda Python 3.12 kurduktan sonra proje klasöründe:

```powershell
py -3.12 -m venv .venv-workbench
.\.venv-workbench\Scripts\python.exe -m pip install -r requirements-workbench.txt
.\run_app.bat
```

`py` yoksa kurulu Python 3.12'nin tam yolunu kullanın. `run_app.bat`, `run_workbench.py` ve `run_tests.bat` hazır olduğunda `.venv-workbench` ortamını seçer. Aynı veri klasörüyle uygulama zaten açıksa ikinci sunucu açılmaz; mevcut adres gösterilir. Kod güncellemesinin yüklenmesi için önce açık uygulama terminalini Ctrl+C ile kapatıp tekrar çalıştırın.

`Failed to fetch` tek başına her zaman SSL sorunu anlamına gelmez: servis kapanması, ağ veya tarayıcı bağlantı hatası da üretebilir. Yeni arayüz bu bağlantı hatasını modelin token, kota ve süre hatalarından ayırır.

### İç ağda bölümlü değerlendirme

`internal_example` profilinde bölümlü çalışma açıktır. Özel bir profil için profil JSON’unda
`"scoped_review": true` kullanabilirsiniz. Alan belirtilmemişse adında DeepSeek geçen modeller bölümlü çalışır.
Düşünme seviyesini sunucunun desteklediği profil ayarı belirler.

Belge açılırken en fazla on kaynak içeren gruplardan mimari çıkarılır. Değerlendirme her gruba
ilgili şema öğelerini gönderir. Ortak arayüzler için ayrıca seçilmiş gruplar karşılaştırılır.
Kapsam bütün olası gereksinim çiftlerini içermez. Çıktı sınırına takılan yerel değerlendirme grubu
en fazla iki düzey küçültülür. Tamamlanamayan işler değerlendirme ayrıntılarından yeniden denenebilir.
Süre ayarı tüm işin toplam bütçesidir.

DeepSeek demosu için Model Ayarları’nda `YOUR-INTERNAL-DEEPSEEK-MODEL-ID` profilini seçip kurum içi
model adını ve servis adresini girin. `profiles/internal_deepseek.json` düşünme seviyesini `low`,
çağrı başına çıktı sınırını 8192, işin toplam süresini 1800 saniye olarak ayarlar. Profilde
`thinking_token_budget` kullanılmaz. Sohbet akışı açıktır.
