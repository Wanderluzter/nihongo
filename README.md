# Nihongo

App web de estudo de japonês baseado no Minna no Nihongo I, para os alunos do curso. A página é um único `www/index.html` (HTML, CSS e JS, sem bibliotecas) mais o `www/portal.js` do login e do painel do curso. O servidor (`server/servidor.py`) guarda contas, turmas, atividades, notas e o treino dos alunos.

Há dois jeitos de rodar:

- **Na internet, pela Vercel**, com os dados num banco Postgres gratuito (Neon ou Supabase). É o jeito para os alunos usarem de qualquer lugar. Veja [Publicar na internet](#publicar-na-internet-vercel--postgres).
- **No próprio computador**, com os dados num arquivo SQLite, sem instalar nada além do Python. Veja [Rodar no próprio computador](#rodar-no-próprio-computador-servidor-local).

No celular ou no computador, o aluno pode instalar o app pelo navegador ("Adicionar à tela inicial" ou "Instalar app"); ele abre numa janela própria, com ícone.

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

## Publicar na internet (Vercel + Postgres)

A Vercel serve a pasta `www/` como site e roda a API como uma função Python (`api/index.py`), que reaproveita o `server/servidor.py`. Como a função não guarda arquivos entre um pedido e outro, os dados ficam num banco Postgres. O endereço do banco vai na variável de ambiente `DATABASE_URL` (ou `POSTGRES_URL`); a função cria as tabelas sozinha no primeiro acesso.

1. **Crie o projeto na Vercel.** Em *Add New → Project*, importe o repositório `nihongo`. Em *Framework Preset*, deixe *Other*; não há comando de build (o `vercel.json` já diz tudo). A Vercel instala o `psycopg` a partir do `requirements.txt`.

2. **Crie o banco**, de um destes jeitos:
   - **Neon pela própria Vercel** (o mais simples): no projeto, abra *Storage → Create Database → Neon (Postgres)*, escolha o plano gratuito e conecte ao projeto. A Vercel cria as variáveis `DATABASE_URL` e `POSTGRES_URL` sozinha.
   - **Supabase** (se preferir usar a sua conta): no projeto do Supabase, abra *Connect* e copie a *connection string* do *Transaction pooler* (porta 6543), com a senha do banco no lugar de `[YOUR-PASSWORD]`. Na Vercel, em *Settings → Environment Variables*, crie `DATABASE_URL` com esse valor. No plano gratuito, o Supabase pausa projetos parados por muito tempo; o Neon só "dorme" e acorda sozinho no próximo acesso (o primeiro pedido demora um pouco mais).

   Depois de criar ou mudar a variável, faça um novo deploy (*Deployments → Redeploy*).

3. **Crie o professor.** No seu computador, na pasta do projeto, rode

   ```
   python server/servidor.py sql-professor --usuario leo --nome "Leo"
   ```

   Ele pede a senha e mostra um SQL. Cole esse SQL no editor SQL do banco (no Neon, *SQL Editor*; no Supabase, *SQL Editor*) e rode uma vez. O SQL cria as tabelas, se ainda não existirem, e o professor; só a versão protegida da senha vai no SQL, não a senha. Se você tiver o `psycopg` instalado, dá também para criar direto: `python server/servidor.py --banco "postgresql://…" criar-professor --usuario leo --nome "Leo"`.

4. **Abra o endereço da Vercel** (por exemplo `https://nihongo-xxxx.vercel.app`), entre com o professor e cadastre turmas e alunos. Para trocar a senha do professor depois, use `--banco "postgresql://…" senha-professor --usuario leo` (precisa do `psycopg`) ou entre no app e troque pela tela de senha.

O que continua valendo na Vercel:

- O aluno recebe uma senha temporária e só consegue trocá-la (ou sair) antes de fazer qualquer outra coisa, mesmo chamando a API direto.
- O limite de senhas erradas é o mesmo descrito abaixo, mas fica no banco (tabela `login_falhas`), então vale para todas as cópias da função e depois de cada deploy. O endereço de cada aluno vem do cabeçalho que a própria Vercel escreve.
- HTTPS é da Vercel. Os cabeçalhos de proteção das páginas (`Content-Security-Policy` e outros) estão no `vercel.json`, iguais aos do servidor local, com uma diferença: na Vercel, o app pode aparecer dentro do portfólio (`https://leobotelho.vercel.app`) e de nenhum outro site. Um teste confere que os dois não se separam. Para mudar o endereço do portfólio, troque-o no `frame-ancestors` do `vercel.json` e no teste.
- Site e API ficam no mesmo endereço, então a função não libera pedidos de outros sites (sem CORS).
- As tabelas são criadas com a segurança por linha (RLS) ligada e sem regras: só o usuário do `DATABASE_URL` as enxerga. No Supabase, isso impede que a API automática do projeto mostre os dados a quem tiver a chave pública dele.

Backup: no Neon e no Supabase, pelo painel do banco (o Neon guarda um histórico curto no plano gratuito; para uma cópia sua, `pg_dump "postgresql://…" > nihongo.sql`).

## Rodar no próprio computador (servidor local)

O servidor é um arquivo só, `server/servidor.py`, e usa apenas o Python (3.10 ou mais novo), sem instalar nada. Ele serve o app e guarda os dados num arquivo SQLite (`server/nihongo.db`, fora do git).

1. Crie o primeiro professor (a senha é pedida no terminal):

   ```
   python server/servidor.py criar-professor --usuario leo --nome "Leo"
   ```

2. Inicie o servidor:

   ```
   python server/servidor.py
   ```

   Abra http://127.0.0.1:8000 e entre com o professor. Para os alunos acessarem de outros computadores da mesma rede, use `python server/servidor.py --host 0.0.0.0` e passe o endereço da máquina (por exemplo `http://192.168.0.10:8000`). Para acesso pela internet, prefira [publicar na Vercel](#publicar-na-internet-vercel--postgres).

3. Na aba Alunos, cadastre cada aluno. O app mostra uma senha temporária uma única vez; o aluno troca por uma dele no primeiro acesso. Enquanto não trocar, o servidor só aceita a troca de senha (e sair), mesmo que alguém chame a API direto. "Nova senha" gera outra se ele esquecer.

Senha errada: depois de 5 erros seguidos de um mesmo endereço numa mesma conta, o servidor pede para esperar 30 segundos, e a espera dobra a cada novo erro (até 15 minutos). Acertar a senha zera a conta daquele endereço. Há também um limite por endereço (30 erros, para quem tenta muitas contas) e por conta (15 erros, para quem tenta de muitos endereços). Assim um aluno que esquece a senha não trava os colegas, mesmo quando todos chegam pelo mesmo túnel.

Outros comandos:

- `python server/servidor.py senha-professor --usuario leo` troca a senha de um professor.
- `python server/servidor.py --porta 9000 --banco /caminho/outro.db` muda a porta e o arquivo de dados.
- `python server/servidor.py --banco "postgresql://…"` usa um banco Postgres em vez do arquivo SQLite (precisa do pacote psycopg: `pip install "psycopg[binary]"`).
- `python server/servidor.py --origens https://exemplo.com` restringe quais outras origens podem chamar a API. O padrão aceita qualquer origem; o login usa token no cabeçalho, não cookie.

O app aberto como arquivo (`www/index.html` direto) mostra um campo "Endereço do servidor" na tela de entrada. Aberto pelo endereço do servidor ou da Vercel, ele usa a API do mesmo endereço e não mostra esse campo.

Faça backup copiando `server/nihongo.db` com o servidor parado.

Testes da API: `python -m unittest discover -s server -v`. Para rodar os mesmos testes num Postgres de teste (o banco é apagado): `NIHONGO_TESTE_PG="postgresql://…" python -m unittest discover -s server -v`.

### Alternativa: abrir o servidor local pela internet

Se preferir deixar o app no seu computador em vez da Vercel, não exponha o `servidor.py` direto na internet (porta aberta no roteador para o Python). Deixe-o ouvindo só na própria máquina (`--host 127.0.0.1`, que é o padrão) e coloque na frente um túnel ou proxy com HTTPS. O servidor já fecha conexões paradas por mais de 20 segundos e atende no máximo 64 conexões ao mesmo tempo, mas quem cuida de HTTPS e do tráfego da internet é o túnel ou proxy.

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
