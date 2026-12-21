# TouchWiz Access

TouchWiz Access is an NVDA add-on for navigating Windows with a laptop's Precision Touchpad. It requires NVDA 2026.1 or later and a compatible touchpad. Gesture detection and the supported finger count can vary by device.

[Download the v0.3.37](https://github.com/sarperarikan/touchwiz-access/releases/tag/v0.3.37) · [English guide](doc/en/readme.html) · [Türkçe kılavuz](doc/tr/readme.html)

## GPT Live 1.2 desktop control

TouchWiz 0.3.37 uses [GPT Live WebRTC](https://developers.openai.com/api/docs/guides/voice-webrtc?api=live) with [Responses delegation](https://developers.openai.com/api/docs/guides/live-delegation) to GPT-6.3 Astra. Microsoft Edge and a paid OpenAI API account with access to both models are required. Enter your key in NVDA Preferences → TouchWiz Access → AI features. The key stays in Windows Credential Manager and is excluded from exported settings.

Set optional standing instructions under AI features. These stay out of exported layouts and accompany every task. Swipe down with four fingers to open Windows Run.

Hide sensitive material on every monitor. Tap with four fingers or press NVDA+Alt+Shift+C. Enter a task and choose Share screen and send command. An isolated, temporary Edge profile streams the entire desktop. The task starts after video begins. Microphone and system audio are not captured. The delegated model receives current frames and NVDA context. Routine actions run directly. Sensitive or uncertain actions are skipped. Product lookup can continue using public listings or a browser search restricted to the requested site. Press NVDA+Alt+Shift+X or tap again to stop.

Word document bodies accept multi-paragraph drafts of up to 4000 characters per call. Supported Windows and NVDA shortcuts include Win+I, Win+U, NVDA+Ctrl+V and NVDA+Ctrl+K. Ask for specific reversible settings and check the result. Protected and read-only controls remain excluded from typing.

## Getting started

1. Download and open `touchwiz-access.nvda-addon`, confirm installation, and restart NVDA.
2. Press `NVDA+Alt+Shift+T` to turn touchpad navigation on or off.
3. Turn your thumb and index finger as if opening a bottle cap to select an element type. Swipe right or left with one finger to move to the next or previous matching element.

Three-finger horizontal swipes cycle through open windows, a three-finger double tap copies, and a three-finger triple tap pastes. A single-finger double tap sends Enter on supported Windows 11 24H2 and later systems. Supported built-in Windows touchpad gestures are temporarily suspended while TouchWiz Access is active.

Double-tap with two fingers in the top or bottom third of the touchpad to send Ctrl+Home or Ctrl+End. On supported Windows 11 24H2 and later systems, NVDA announces when the browse cursor reaches the beginning or end of the document.

Open **NVDA → Preferences → TouchWiz Access** and select **General** to enable touchpad navigation when NVDA starts. This option is off by default. **General → Open user guide** opens the offline guide included with the add-on.

Under **Gesture customization**, assign actions, manage application profiles, or choose **Start gesture wizard…**. In the wizard, select **NVDA action → Choose action…**. Search by name or filter by category, select a command, and choose **OK**.

The optional Windows AI helper is separate and is not included in the store package. GPT Live works without it. The **Describe with Windows AI** rotor mode describes a cropped screenshot of the focused area using the on-device Windows AI model. See the [Windows AI instructions](doc/en/readme.html#windows-ai).

## Türkçe

Cihazda görsel betimleme için ayrı Windows AI yardımcısı gerekir. Mağaza paketi bu bileşeni içermez. GPT Live bu bileşen olmadan çalışır.

Yapay zekâ özelliklerinde kalıcı talimat yazabilirsiniz. Talimat her görevle birlikte gönderilir ve dışa aktarılan dosyaya eklenmez. Dört parmakla tek dokunuş görev ekranını, dört parmakla aşağı kaydırma Çalıştır penceresini açar.

TouchWiz Access, Windows dizüstü bilgisayarlarda dokunmatik yüzeyle gezinmek için geliştirilmiş bir NVDA eklentisidir. NVDA 2026.1 veya üzeri ve uyumlu bir Windows Precision Touchpad gerektirir. Hareket algılama ve desteklenen parmak sayısı cihaza göre değişebilir.

1. [Sürüm sayfasından](https://github.com/sarperarikan/touchwiz-access/releases/tag/v0.3.37) `touchwiz-access.nvda-addon` dosyasını indirip açın. Kurulumu onaylayıp NVDA’yı yeniden başlatın.
2. `NVDA+Alt+Shift+T` ile dokunmatik yüzeyle gezinmeyi açın veya kapatın.
3. Baş ve işaret parmağınızı şişe kapağı çevirir gibi döndürerek bir öğe türü seçin. Tek parmakla sağa ya da sola kaydırarak bu türdeki sonraki veya önceki öğeye gidin.

Üç parmakla yatay kaydırma açık pencereler arasında geçiş yapar; üç parmakla çift dokunma kopyalar, üç kez dokunma yapıştırır. Desteklenen Windows 11 24H2 ve üzeri sistemlerde tek parmakla çift dokunma Enter işlevi görür. TouchWiz açıkken Windows’un desteklenen yerleşik dokunmatik yüzey hareketleri geçici olarak duraklatılır.

Dokunmatik yüzeyin üst veya alt üçte birlik bölümünde iki parmakla çift dokunarak Ctrl+Home veya Ctrl+End gönderin. Desteklenen Windows 11 24H2 ve üzeri sistemlerde NVDA, tarama imleci belgenin başına veya sonuna ulaştığında sesli bildirim verir.

**NVDA → Tercihler → TouchWiz Access** yolundan hareketleri özelleştirebilir, uygulama profilleri oluşturabilir ve hareket sihirbazını açabilirsiniz. Çevrimdışı kılavuza **Genel → Kullanım kılavuzunu aç** düğmesinden ulaşabilirsiniz.

**Windows AI ile betimle** rotor seçeneği odaktaki alanın kırpılmış ekran görüntüsünü cihazdaki Windows AI modeliyle betimler. [Windows AI kullanım adımları](doc/tr/readme.html#windows-ai).

## Building from source

Run these commands from the repository root with Python 3.

```sh
python -m pip install Babel
python build.py
```

A build without a bundled helper can use a separately installed TouchWiz Windows AI MSIX. To build a single NVDA archive that includes the x64 helper for local testing, run the following from the project directory.

```powershell
.\windows-ai\build.ps1 -UnsignedDevelopment
python build.py --output-dir ../dist --windows-ai-helper dist/windows-ai/TouchWizAccess.WindowsAI.unsigned-dev.msix
```

An unsigned development helper requires a Windows administrator at installation. For distribution, build with a trusted code-signing certificate and pass the resulting signed MSIX to `--windows-ai-helper`. See the [Windows AI helper build and setup instructions](windows-ai/README.md).

The build writes `dist/touchwiz-access.nvda-addon`. To use the adjacent workspace distribution directory, run `python build.py --output-dir ../dist`. Each successful build replaces the previous package in its output directory, then removes superseded versioned TouchWiz Access packages there.

## Feedback and license

When [reporting an issue](https://github.com/sarperarikan/touchwiz-access/issues), include your touchpad or laptop model, Windows and NVDA versions, the application, the gesture, and the expected and actual behavior.

Developed by [Sarper Arıkan](https://sarperarikan.net). The project is licensed under the [GNU General Public License v2 or later](COPYING.txt).
