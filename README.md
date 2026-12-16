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
- **Login e painel do curso** (precisa do servidor, veja abaixo):
  - **Professor**: turmas (com link da aula e link do chat do grupo no Discord), cadastro de alunos com senha temporária, atividades, tarefas e provas por turma ou só para alguns alunos, correção com nota e comentário, boletim da turma e cronograma de aulas (com repetição semanal).
  - **Aluno**: próxima aula com os botões "Entrar na aula" e "Chat do grupo", atividades pendentes, entrega de respostas, notas e cronograma. A aba Estudar abre os módulos de prática.
  - Quem não quiser entrar pode usar "Estudar sem entrar": a prática funciona como antes, sem servidor.

## Rodar no navegador

Abra `www/index.html`. A prática funciona offline ("Estudar sem entrar"); as fontes vêm do Google Fonts quando há internet e, sem ela, o app usa fontes do sistema. Para o login e o painel, rode o servidor.

## Servidor (login, turmas, atividades, notas e cronograma)

O servidor é um arquivo só, `server/servidor.py`, e usa apenas o Python (3.10 ou mais novo), sem instalar nada. Ele serve o app e guarda os dados num arquivo SQLite (`server/nihongo.db`, fora do git).

1. Crie o primeiro professor (a senha é pedida no terminal):

   ```
   python server/servidor.py criar-professor --usuario leo --nome "Leo"
   ```

2. Inicie o servidor:

   ```
   python server/servidor.py
   ```

   Abra http://127.0.0.1:8000 e entre com o professor. Para os alunos acessarem de outros computadores da mesma rede, use `python server/servidor.py --host 0.0.0.0` e passe o endereço da máquina (por exemplo `http://192.168.0.10:8000`). Para acesso pela internet, o servidor precisa rodar numa máquina com endereço público (um computador sempre ligado com a porta liberada no roteador, ou um servidor/VPS), de preferência atrás de HTTPS.

3. Na aba Alunos, cadastre cada aluno. O app mostra uma senha temporária uma única vez; o aluno troca por uma dele no primeiro acesso. "Nova senha" gera outra se ele esquecer.

Outros comandos:

- `python server/servidor.py senha-professor --usuario leo` troca a senha de um professor.
- `python server/servidor.py --porta 9000 --banco /caminho/outro.db` muda a porta e o arquivo de dados.
- `python server/servidor.py --origens tauri://localhost,http://tauri.localhost` restringe quais origens (o `.exe`, por exemplo) podem chamar a API. O padrão aceita qualquer origem; o login usa token no cabeçalho, não cookie.

O app aberto como arquivo ou pelo `.exe` mostra um campo "Endereço do servidor" na tela de entrada.

Faça backup copiando `server/nihongo.db` com o servidor parado.

Testes da API: `python -m unittest discover -s server -v`.

## Gerar o .exe (Windows)

1. Instale o [Rust](https://rustup.rs) e os [C++ Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/) (opção "Desktop development with C++"). Reabra o terminal.
2. Gere os ícones: `pip install pillow` e `python tools/make_icons.py`.
3. `cargo install tauri-cli --version "^2.0.0"` (só na primeira vez).
4. Na raiz do projeto: `cargo tauri build`.

O executável fica em `src-tauri/target/release/nihongo-study.exe`. Para testar sem empacotar, use `cargo tauri dev`.

O `Cargo.lock` não está incluído; o Cargo o cria no primeiro build. O `.exe` não é assinado, então o SmartScreen pode avisar na primeira abertura ("Mais informações" → "Executar assim mesmo").
