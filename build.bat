@echo off
rem Paketleri gunceller ve uygulamayi derler. Bir site calismayi birakirsa once bunu calistirin.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3.11 -m venv .venv || goto :hata
.venv\Scripts\python -m pip install -q -U --use-feature=truststore pip || goto :hata
.venv\Scripts\python -m pip install -q -U -r requirements.txt || goto :hata
.venv\Scripts\python test_downloader.py || goto :hata
.venv\Scripts\pyinstaller --noconfirm MedyaIndirici.spec || goto :hata
.venv\Scripts\python -c "import shutil; shutil.make_archive('dist/medya-atolyesi-eklenti', 'zip', 'eklenti')" || goto :hata
echo Derleme tamamlandi.
pause
exit /b 0
:hata
echo HATA: derleme tamamlanamadi, yukaridaki mesaja bakin.
pause
exit /b 1
