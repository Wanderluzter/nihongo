# Nihongo

App de estudo de japonês baseado no Minna no Nihongo I. É um único `www/index.html` (HTML, CSS e JS, sem bibliotecas) que roda no navegador ou empacotado como `.exe` com Tauri.

## O que tem

- **Hiragana/Katakana**: prática por grupo (básico, dakuten/handakuten, combinações), catálogo com ordem dos traços animada (dados do KanjiVG, CC BY-SA 3.0, embutidos).
- **Vocabulário**: lições 1 a 25, prática por lição e lista completa com busca.
- **Partículas**: は・が・を・に・で・へ・と・も・の・から・まで・か em frases-modelo.
- **Modo Misto**: uma sessão com os três módulos.
- Resposta por cartão ou digitando; repetição espaçada (Leitner, 5 caixas). Sem login, o progresso fica só no navegador (`localStorage`); com login de aluno, fica no servidor.
- Áudio (síntese de voz do sistema) só depois de responder. Precisa de uma voz japonesa instalada no sistema.
- Kanji: reservado, ainda não implementado.
- **Login e painel do curso** (precisa do servidor, veja abaixo):
  - **Professor**: turmas (com link da aula e link do chat do grupo no Discord), cadastro de alunos com senha temporária, atividades, tarefas e provas por turma ou só para alguns alunos, correção com nota e comentário, boletim da turma e cronograma de aulas (com repetição semanal).
  - **Treino** (professor): o que cada aluno praticou na área Estudar. Por turma: último treino, dias de prática nos últimos 7 e 30 dias, respostas da semana, porcentagem de acerto, vocabulário, kana e partículas dominados, um mapa de palavras dominadas por lição do Minna no Nihongo e a lista do que a turma mais erra. Por aluno: atividade dos últimos 30 dias, números por lição e os itens em que ele mais erra.
  - **Aluno**: próxima aula com os botões "Entrar na aula" e "Chat do grupo", atividades pendentes, entrega de respostas, notas e cronograma. A aba Estudar abre os módulos de prática; cada resposta é salva na conta dele (se a internet cair, as respostas esperam no navegador e vão depois), e o progresso aparece igual em qualquer aparelho em que ele entrar.
  - Quem não quiser entrar pode usar "Estudar sem entrar": a prática funciona como antes, sem servidor, e nada vai para o professor. Esse progresso local não é misturado com o da conta.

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

   Abra http://127.0.0.1:8000 e entre com o professor. Para os alunos acessarem de outros computadores da mesma rede, use `python server/servidor.py --host 0.0.0.0` e passe o endereço da máquina (por exemplo `http://192.168.0.10:8000`). Para acesso pela internet, veja [Abrir para os alunos pela internet](#abrir-para-os-alunos-pela-internet).

3. Na aba Alunos, cadastre cada aluno. O app mostra uma senha temporária uma única vez; o aluno troca por uma dele no primeiro acesso. Enquanto não trocar, o servidor só aceita a troca de senha (e sair), mesmo que alguém chame a API direto. "Nova senha" gera outra se ele esquecer.

Senha errada: depois de 5 erros seguidos de um mesmo endereço numa mesma conta, o servidor pede para esperar 30 segundos, e a espera dobra a cada novo erro (até 15 minutos). Acertar a senha zera a conta daquele endereço. Há também um limite por endereço (30 erros, para quem tenta muitas contas) e por conta (15 erros, para quem tenta de muitos endereços). Assim um aluno que esquece a senha não trava os colegas, mesmo quando todos chegam pelo mesmo túnel.

Outros comandos:

- `python server/servidor.py senha-professor --usuario leo` troca a senha de um professor.
- `python server/servidor.py --porta 9000 --banco /caminho/outro.db` muda a porta e o arquivo de dados.
- `python server/servidor.py --origens tauri://localhost,http://tauri.localhost` restringe quais origens (o `.exe`, por exemplo) podem chamar a API. O padrão aceita qualquer origem; o login usa token no cabeçalho, não cookie.

O app aberto como arquivo ou pelo `.exe` mostra um campo "Endereço do servidor" na tela de entrada.

Faça backup copiando `server/nihongo.db` com o servidor parado.

Testes da API: `python -m unittest discover -s server -v`.

### Abrir para os alunos pela internet

Não exponha o `servidor.py` direto na internet (porta aberta no roteador para o Python). Deixe-o ouvindo só na própria máquina (`--host 127.0.0.1`, que é o padrão) e coloque na frente um túnel ou proxy com HTTPS. O servidor já fecha conexões paradas por mais de 20 segundos e atende no máximo 64 conexões ao mesmo tempo, mas quem cuida de HTTPS e do tráfego da internet é o túnel ou proxy.

Diga ao servidor quem está na frente, para ele saber o endereço real de cada aluno (é o que o limite de senha errada usa). O cabeçalho só é aceito quando a conexão vem da própria máquina; de outro lugar, é ignorado.

- **Cloudflare Tunnel** (não precisa abrir porta no roteador): instale o `cloudflared`, crie um túnel apontando para `http://127.0.0.1:8000` e rode o servidor com

  ```
  python server/servidor.py --proxy cloudflare
  ```

  Para um teste rápido, `cloudflared tunnel --url http://127.0.0.1:8000` gera um endereço `https://….trycloudflare.com` temporário.

- **Caddy ou nginx** na mesma máquina (com HTTPS): aponte o proxy para `127.0.0.1:8000` (no Caddy, `reverse_proxy 127.0.0.1:8000`; no nginx, `proxy_pass http://127.0.0.1:8000;` com `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`) e rode

  ```
  python server/servidor.py --proxy x-forwarded-for
  ```

Sem `--proxy`, o servidor usa o endereço da conexão. Atrás de um túnel, todos os alunos pareceriam vir do mesmo endereço.

### API do treino

- `POST /api/treino` (aluno): `{"lote": "código único", "respostas": [{"item": "v12", "modulo": "vocab", "licao": 2, "resultado": "certo|quase|errado", "caixa": 1-5, "dia": "AAAA-MM-DD"}]}`. Até 500 respostas por lote; um lote repetido é ignorado. `licao` só no vocabulário.
- `GET /api/treino/meu` (aluno): caixas de cada item e totais, para montar o progresso em outro aparelho.
- `GET /api/treino/turmas/<id>` e `GET /api/treino/alunos/<id>` (professor): resumo da turma e de um aluno.

Os itens são guardados pelo código que o app usa (`k-hira-あ`, `v12`, `p-0-1`). O código do vocabulário é a posição da palavra na lista; se a lista mudar de ordem, o histórico antigo passa a apontar para outra palavra.

## Gerar o .exe (Windows)

1. Instale o [Rust](https://rustup.rs) e os [C++ Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/) (opção "Desktop development with C++"). Reabra o terminal.
2. Gere os ícones: `pip install pillow` e `python tools/make_icons.py`.
3. `cargo install tauri-cli --version "^2.0.0"` (só na primeira vez).
4. Na raiz do projeto: `cargo tauri build`.

O executável fica em `src-tauri/target/release/nihongo-study.exe`. Para testar sem empacotar, use `cargo tauri dev`.

O `Cargo.lock` não está incluído; o Cargo o cria no primeiro build. O `.exe` não é assinado, então o SmartScreen pode avisar na primeira abertura ("Mais informações" → "Executar assim mesmo").
