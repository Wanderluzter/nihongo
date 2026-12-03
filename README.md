# Nihongo

App de estudo de japonês baseado no Minna no Nihongo I. É um único `www/index.html` (HTML, CSS e JS, sem bibliotecas) que roda no navegador ou empacotado como `.exe` com Tauri.

## O que tem

- **Hiragana/Katakana**: prática por grupo (básico, dakuten/handakuten, combinações), catálogo com ordem dos traços animada (dados do KanjiVG, CC BY-SA 3.0, embutidos).
- **Vocabulário**: lições 1 a 25, prática por lição e lista completa com busca.
- **Partículas**: は・が・を・に・で・へ・と・も・の・から・まで・か em frases-modelo.
- **Modo Misto**: uma sessão com os três módulos.
- Resposta por cartão ou digitando; repetição espaçada (Leitner, 5 caixas); progresso salvo em `localStorage`.
- Áudio (síntese de voz do sistema) só depois de responder. Precisa de uma voz japonesa instalada no sistema.
- Kanji: reservado, ainda não implementado.

## Rodar no navegador

Abra `www/index.html`. Funciona offline; as fontes vêm do Google Fonts quando há internet e, sem ela, o app usa fontes do sistema.

## Gerar o .exe (Windows)

1. Instale o [Rust](https://rustup.rs) e os [C++ Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/) (opção "Desktop development with C++"). Reabra o terminal.
2. Gere os ícones: `pip install pillow` e `python tools/make_icons.py`.
3. `cargo install tauri-cli --version "^2.0.0"` (só na primeira vez).
4. Na raiz do projeto: `cargo tauri build`.

O executável fica em `src-tauri/target/release/nihongo-study.exe`. Para testar sem empacotar, use `cargo tauri dev`.

O `Cargo.lock` não está incluído; o Cargo o cria no primeiro build. O `.exe` não é assinado, então o SmartScreen pode avisar na primeira abertura ("Mais informações" → "Executar assim mesmo").
