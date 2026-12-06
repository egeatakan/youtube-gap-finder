# YouTube Gap Finder: belgesel konu boşluğu bulucu

🇬🇧 [English README](README.md)

İnsanların merak ettiği ama YouTube'da iyi uzun videosu olmayan konuları bulur.

- **Talep:** Wikipedia sayfa görüntülenmeleri (son 12 ay, ücretsiz API)
- **Arz:** YouTube'daki ilgili İngilizce uzun videolar (8 dk+) ve izlenmeleri
- **Bonus:** İngilizce Wikipedia'da makalesi olmayan ya da çok kısa olan konular. Bunlar Türkçe/İtalyanca kaynakta kalmış, global izleyiciye anlatılmamış hikâyeler.

## İndir ve çalıştır

Kullanmak için programlama bilmene gerek yok.

### Windows: hazır uygulama

1. **[Releases](../../releases/latest)** sayfasını aç ve **`GapFinder.exe`**'yi indir.
2. Kendi klasörüne koy (örneğin `Belgeler\GapFinder`). Ayarlarını ve sonuçlarını yanına kaydeder.
3. Çift tıkla. Uygulama ücretli bir sertifikayla imzalı olmadığı için Windows mavi bir **"Windows bilgisayarınızı
   korudu"** penceresi gösterebilir. **Ek bilgi → Yine de çalıştır** de.
   - Windows bunun yerine **"Akıllı Uygulama Denetimi engelledi"** diyorsa "yine de çalıştır" seçeneği yoktur.
     Aşağıdaki Python yolunu kullan.

### Her bilgisayarda: Python ile (Windows, macOS, Linux)

1. [python.org](https://www.python.org/downloads/) adresinden **Python 3.11 veya üstünü** kur.
   Windows'ta kurulumda **"Add python.exe to PATH"** kutusunu işaretle.
2. Bu sayfada **Code → Download ZIP**'e tıkla ve zip'i bir klasöre çıkar.
3. O klasörde bir terminal aç (Windows: klasörün içinde sağ tık → *Terminalde aç*) ve şunu çalıştır:
   ```
   pip install -r requirements.txt -r requirements-app.txt
   ```
4. Uygulamayı başlat: Windows'ta **`start.bat`**'a çift tıkla; macOS veya Linux'ta `python3 gap_finder_gui.py`.

### Uygulamada ilk adımlar

1. **Settings → YouTube API key.** Ücretsiz anahtar almak için: [Google Cloud Console](https://console.cloud.google.com)
   → proje oluştur → *APIs & Services → Library* → **YouTube Data API v3**'ü etkinleştir → *Credentials → Create
   credentials → API key*. Anahtarı yapıştır ve **Save**'e bas.
2. **What to look for:** konuları YouTube etiketi gibi yaz (her birinden sonra Enter), hazır konulardan seç,
   taranacak dilleri işaretle. **Save**'e bas.
3. **Scan → Start scan.** Birkaç dakika sürer; bitince liste kendiliğinden açılır.

YouTube her anahtara günde yaklaşık **10.000 birim** veriyor (kabaca 90 konu). Kota İtalya saatiyle 09:00'da
sıfırlanır; sonuçlar önbellekte tutulduğu için ertesi günkü tarama kaldığı yerden devam eder.

## Neler rakip sayılıyor

Bir konuya karşı sadece **İngilizce** uzun videolar (8+ dk) rakip sayılır, çünkü bu araç İngilizce bir kanal için yapıldı. Diğer dillerdeki uzun videolar sadece %30 ağırlıkla sayılır (`foreign_views_weight`): YouTube bazılarına otomatik İngilizce dublaj ekliyor ve yurt dışında çok anlatılmış bir konunun genelde biraz İngilizcesi de oluyor; ama sadece İtalyanca anlatılmış bir konu, İngilizce anlatılmış olandan çok daha iyi bir boşluktur. Videonun dili YouTube'un kendi bilgisinden alınır, yoksa başlığından tahmin edilir.

YouTube'a bakılmadan önce her sayfanın ne olduğu Wikidata'ya sorulur. Futbol ve spor kulüpleri, siyasi partiler, görevdeki (hayattaki) politikacılar ve zamansız kavramlar ("Chapter 11", "özel şirket") elenir; elle eklenen konular asla elenmez. Bunu `config.toml`'daki `[filters]` bölümünden kapatabilir ya da değiştirebilirsin.

## Komut satırı için kurulum

Python 3.11 veya üstü gerekir.

```
pip install -r requirements.txt
```

Wikimedia, isteklerde bir iletişim adresi istiyor. E-postanı klasördeki `.env` dosyasına `GAPFINDER_CONTACT=sen@ornek.com` diye yaz (uygulamada: Settings → Your e-mail). `.env` git'e gitmez, böylece `config.toml` herkesle paylaşılabilir.

### YouTube API anahtarı (ücretsiz)

1. https://console.cloud.google.com → yeni proje aç
2. "APIs & Services → Library" → **YouTube Data API v3** → Enable
3. "Credentials → Create credentials → API key"
4. Anahtarı ortam değişkeni olarak ver:
   - Windows PowerShell: `$env:YOUTUBE_API_KEY="AIza..."`
   - Kalıcı yapmak için: `setx YOUTUBE_API_KEY "AIza..."` (yeni terminal aç)

## Masaüstü uygulaması

`GapFinder.exe` tüm işi tek pencereden yapar: YouTube API anahtarını yapıştırıp kaydedersin (bilgisayarındaki, git'e gitmeyen `.env` dosyasında durur), bugünkü kotayı görürsün, **Start scan** ile taramayı başlatır, sonuçları aynı pencerede incelersin.

- **Başlangıç ekranı:** tek bir **Start scan** düğmesi ve ilerleme çubuğu; sonuçları açmak için **Show list**.
- **Konu listesi:** her sütuna göre sıralanır, arama yapılabilir; en iyi konular, İngilizce makalesi olmayanlar ya da yıldızladıkların filtrelenebilir. Skoru 4 ve üstü olan satırlar yeşil. Bir konu seçince sağda ayrıntıları ve Wikipedia sayfasını ya da en güçlü rakip videoyu açan düğmeler çıkar.
- **Ne aranacak:** hikâye türlerini (skandallar, batan şirketler, dolandırıcılık, yolsuzluk, felaketler, teknoloji arızaları) ve hangi Wikipedia'ların taranacağını (İngilizce, Türkçe, İtalyanca, Almanca, Fransızca, İspanyolca) seçersin; kendi konularını da YouTube etiketi gibi yazarsın (Enter ya da virgülle eklenir). Bir konu seçili her dilde aranır; kutunun yanındaki menüden tek bir dil seçersen sadece orada aranır (`it:crac`). Bir Wikipedia linki yapıştırırsan tam o sayfa ya da kategori eklenir. Seçim `sources.toml` dosyasına kaydedilir ve `config.toml`'daki tohumların yerine geçer; silersen (ya da "Use the default list"e basarsan) varsayılana dönersin.
- **★** ile konuları kısa listeye eklersin (`starred.txt`); "Export…" listeyi CSV olarak kaydeder.

Exe'yi GitHub'daki Releases / Actions bölümünden indirebilir ya da Windows'ta kendin derleyebilirsin:

```
build_exe.bat
```

Bu, `GapFinder.exe`'yi `config.toml` ile aynı klasöre koyar; ikisi aynı klasörde kalmalı (önbellek ve sonuçlar da oraya yazılır). Derlemeden önce `pip install -r requirements-app.txt`, sonra `python gap_finder_gui.py` komutuyla (ya da `start.bat`'a çift tıklayarak) aynı pencereyi açabilirsin. Komut satırı kullanımı eskisi gibi çalışır.

## Kullanım

```
# 1) Önce API anahtarı olmadan sadece talebe bak (hızlı test)
python gap_finder.py scan --no-youtube

# 2) Tam tarama
python gap_finder.py scan

# Kategori adı bulmak için (Türkçe/İtalyanca kategori adları farklıdır)
python gap_finder.py categories --wiki tr --search iflas
python gap_finder.py categories --wiki it --search scandali
python gap_finder.py categories --wiki en --search "software failures"
```

Sonuç `results.csv` dosyasına yazılır, en iyi 25 konu da terminalde listelenir.

## Kota ve önbellek

- YouTube günlük kotası 10.000 birim. Her konu ~101 birim tutuyor, yani **günde ~88 konu** kontrol edilebilir.
- Her şey `gapfinder_cache.sqlite` dosyasında önbelleğe alınıyor. Script'i her gün tekrar çalıştırırsan kaldığı yerden devam eder ve daha önce kontrol ettiği konular için kota harcamaz.
- Konular talep sırasıyla kontrol ediliyor. 300 adaylık bir liste 3–4 günde tamamen taranır.

## Sonuçları okuma

| sütun | anlamı |
|---|---|
| `score` | Fırsat skoru, yüksek = iyi. ~4+ çok umut verici, 2'nin altı muhtemelen doymuş |
| `demand` | Yıllık Wikipedia görüntülenmesi (kaynak dil + İngilizce) |
| `en_title` boş | İngilizce Wikipedia'da makale yok, büyük olasılıkla anlatılmamış hikâye |
| `yt_long` | İlgili uzun video sayısı (ilk 25 sonuç içinde) |
| `yt_long_views_sum` | Bu videoların toplam izlenmesi, yani rakiplerin ne kadar güçlü olduğu |
| `yt_top_url` | En güçlü rakip video. Bir izle: kalitesi düşükse fırsat hâlâ var |
| `yt_newest_long_year` | En yeni rakip uzun video. Eskiyse güncel bir anlatıma yer var |

Skor formülü: `log10(talep) + bonuslar − 0.5 × log10(rakip izlenmeleri)`. Ağırlıkları `config.toml` içindeki `[scoring]` bölümünden değiştirebilirsin.

## Dikkat

- Skor bir filtre, karar değil. İlk 20–30 konunun rakip videolarına kendin göz at.
- `list_page` tohumları gürültülüdür (listedeki her linki alır, örneğin "NASA"). Ama asıl rakiplerin çok izlenmesi bunları zaten aşağı iter.
- Türkçe veya İtalyanca bir konunun İngilizce başlığı yoksa YouTube'da orijinal başlığıyla aranır. Bu konuların `yt_long` değeri 0 çıkabilir. Sonucu kendin de İngilizce birkaç farklı aramayla kontrol et.
- Yeni konu alanı eklemek için `config.toml` dosyasına yeni bir `[[seeds]]` bloğu ekle.
