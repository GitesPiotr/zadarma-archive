# Zadarma Archive 2.2.0

Niezależna aplikacja desktopowa do pobierania nagrań z własnego konta Zadarmy i tworzenia raportów XLSX z wykresami.

## Pobieranie wersji testowej

W zakładce Actions wybierz udany przebieg „Build Zadarma Archive portable”. W sekcji Artifacts pobierz Zadarma_Archive_Portable i rozpakuj pobrany plik. Wewnątrz znajduje się ZIP z aplikacją i suma kontrolna SHA-256. Wersje testowe nie mają podpisu zaufanego wydawcy ani notaryzacji Apple.

## Bezpieczeństwo

Wpisuj klucze wyłącznie w lokalnym oknie ustawień. Nie publikuj kluczy, raportów, logów połączeń ani nagrań w repozytorium lub zgłoszeniach.

## Budowanie

Uruchom testy poleceniem `python -m unittest discover -v`. Kompilacje Windows x64, macOS Intel i macOS Apple Silicon wykorzystują PyInstaller na natywnych maszynach. Konfiguracja znajduje się w katalogu .github/workflows.
