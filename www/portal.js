/* ============================================================
   PORTAL — login e áreas de professor e aluno.
   Conversa com o servidor em server/servidor.py (API em /api/).
   As telas de estudo (kana, vocabulário, partículas) continuam no index.html.
   ============================================================ */

const P = {
  usuario: null,     // {id, papel, nome, usuario, trocar_senha}
  aba: null,         // aba atual do painel
  det: null,         // {tipo:'turma'|'atividade', id}
  editando: null,    // {tipo:'aula'|'turma'|'atividade', id}
  filtroTurma: null, // id da turma nas listas de atividades e cronograma
  d: {},             // dados carregados da aba
  carregando: false,
  aviso: null,       // {tipo:'ok'|'erro', html}
  treinoTurma: null, // turma escolhida na aba Treino (professor)
};
window.P = P;

const CHAVE_TOKEN = 'nihongo-token';
const CHAVE_SERVIDOR = 'nihongo-servidor';
const TIPOS = {atividade:'Atividade', tarefa:'Tarefa', prova:'Prova'};

/* ---------- utilidades ---------- */
function h(s){
  return (s==null?'':String(s)).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
    .replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}
function urlSegura(u){ return /^https?:\/\//i.test(u||'') ? u : ''; }
function linkBtn(url, texto, cls){
  const u = urlSegura(url);
  if(!u) return '';
  return `<a class="${cls||'pbtn'}" href="${h(u)}" target="_blank" rel="noopener noreferrer">${texto}</a>`;
}
function fmtDataHora(iso){
  if(!iso) return '';
  return new Date(iso).toLocaleString('pt-BR',{weekday:'short',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
}
function fmtData(iso){
  if(!iso) return '';
  return new Date(iso).toLocaleDateString('pt-BR',{weekday:'long',day:'2-digit',month:'long'});
}
function fmtHora(iso){
  return new Date(iso).toLocaleTimeString('pt-BR',{hour:'2-digit',minute:'2-digit'});
}
function paraInput(iso){
  if(!iso) return '';
  const d = new Date(iso), z = n=>String(n).padStart(2,'0');
  return `${d.getFullYear()}-${z(d.getMonth()+1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`;
}
function deInput(v){ return v ? new Date(v).toISOString() : null; }
function fmtNota(n){ return n==null ? '—' : (Math.round(n*10)/10).toString().replace('.',','); }
function lerForm(form){ return Object.fromEntries(new FormData(form).entries()); }
function opcoesLicao(sel){
  let s = '<option value="">—</option>';
  for(let i=1;i<=25;i++) s += `<option value="${i}" ${Number(sel)===i?'selected':''}>Lição ${i}</option>`;
  return s;
}
function opcoesTurma(turmas, sel, vazio){
  return (vazio?`<option value="">${vazio}</option>`:'') +
    turmas.map(t=>`<option value="${t.id}" ${Number(sel)===t.id?'selected':''}>${h(t.nome)}</option>`).join('');
}
function avisar(tipo, html){ P.aviso = {tipo, html}; }
function erro(e){ avisar('erro', h(e.message||String(e))); }

/* ---------- servidor ---------- */
function apiBase(){
  // Aberto pelo endereço do app (na internet ou no servidor local): a API fica no mesmo endereço.
  if(/^https?:$/.test(location.protocol)) return '';
  // Aberto como arquivo (file://): é preciso dizer onde está o servidor.
  const salvo = localStorage.getItem(CHAVE_SERVIDOR);
  return salvo ? salvo.replace(/\/+$/,'') : null;
}

async function api(metodo, caminho, corpo){
  const base = apiBase();
  if(base===null) throw new Error('Informe o endereço do servidor na tela de entrada.');
  const headers = {'Content-Type':'application/json'};
  const token = localStorage.getItem(CHAVE_TOKEN);
  if(token) headers.Authorization = 'Bearer '+token;
  let r;
  try{
    r = await fetch(base+caminho, {method:metodo, headers, body: corpo===undefined?undefined:JSON.stringify(corpo)});
  }catch(e){
    throw new Error('Não consegui falar com o servidor. Confira a internet e o endereço do servidor.');
  }
  let dados = {};
  try{ dados = await r.json(); }catch(e){}
  if(r.status===401 && caminho!=='/api/login'){
    sairLocal();
    avisar('erro', h(dados.erro||'Entre de novo.'));
    view = 'p-login'; render();
    throw new Error(dados.erro||'Sessão encerrada.');
  }
  if(r.status===403 && dados.codigo==='trocar_senha' && P.usuario){
    // O servidor exige trocar a senha temporária antes de qualquer outra coisa.
    P.usuario.trocar_senha = true;
    view = 'p-senha'; render();
    throw new Error(dados.erro||'Troque a senha temporária.');
  }
  if(!r.ok) throw new Error(dados.erro || ('Erro '+r.status));
  return dados;
}

function sairLocal(){
  localStorage.removeItem(CHAVE_TOKEN);
  P.usuario = null; P.d = {}; P.det = null; P.editando = null; P.aba = null;
  loadProgress(); // volta ao progresso de quem estuda sem entrar
}

/* Depois de entrar (e de trocar a senha temporária, se for o caso). */
function aoEntrar(){
  if(P.usuario && P.usuario.papel==='aluno') carregarTreinoAluno();
}

/* ---------- navegação ---------- */
async function iniciarPortal(){
  if(!localStorage.getItem(CHAVE_TOKEN) || apiBase()===null){ view = 'p-login'; return; }
  try{
    const r = await api('GET','/api/eu');
    P.usuario = r.usuario;
    if(P.usuario.trocar_senha){ view = 'p-senha'; return; }
    view = 'p-painel';
    P.aba = P.usuario.papel==='professor' ? 'turmas' : 'inicio';
    aoEntrar();
    await carregar(false);
  }catch(e){
    if(view!=='p-login'){ view = 'p-login'; erro(e); }
  }
}
window.iniciarPortal = iniciarPortal;

function irPainel(){
  if(!P.usuario){ view='p-login'; render(); return; }
  view='p-painel'; carregar();
}
P.ir = function(aba){
  if(aba==='estudar'){ P.det = null; P.editando = null; P.aviso = null; view='home'; currentModule=null; render(); return; }
  P.aba = aba; P.det = null; P.editando = null; P.aviso = null; view = 'p-painel';
  carregar();
};
P.abrir = function(tipo, id){ P.det = {tipo, id}; P.editando = null; P.aviso = null; carregar(); };
P.voltar = function(){ P.det = null; P.editando = null; carregar(); };
P.editar = function(tipo, id){ P.editando = {tipo, id}; render(); window.scrollTo(0,0); };
P.cancelarEdicao = function(){ P.editando = null; render(); };
P.filtrar = function(id){ P.filtroTurma = id; render(); };
P.fecharAviso = function(){ P.aviso = null; render(); };

let carregamento = 0;
async function carregar(redesenhar=true){
  const meu = ++carregamento; // se outra tela for aberta no meio, só o pedido mais novo vale
  P.carregando = true;
  if(redesenhar) render();
  let dados;
  try{
    dados = await carregarDados();
  }catch(e){ if(P.usuario && meu===carregamento) erro(e); }
  if(meu!==carregamento) return;
  if(dados) P.d = dados;
  P.carregando = false;
  if(redesenhar) render();
}

async function carregarDados(){
  const g = c=>api('GET', c);
  if(P.usuario.papel==='professor'){
    if(P.det && P.det.tipo==='treino-aluno') return {treinoAluno: await g(`/api/treino/alunos/${P.det.id}`)};
    if(P.det && P.det.tipo==='turma'){
      const [t, al, bol, au] = await Promise.all([g(`/api/turmas/${P.det.id}`), g('/api/alunos'), g(`/api/turmas/${P.det.id}/boletim`), g('/api/aulas')]);
      return {turma:t.turma, alunos:al.alunos, boletim:bol, aulas:au.aulas.filter(a=>a.turma_id===P.det.id)};
    }
    if(P.det && P.det.tipo==='atividade'){
      const [a, t] = await Promise.all([g(`/api/atividades/${P.det.id}`), g('/api/turmas')]);
      return {atividade:a.atividade, turmas:t.turmas};
    }
    if(P.aba==='turmas') return {turmas:(await g('/api/turmas')).turmas};
    if(P.aba==='alunos'){
      const [a, t] = await Promise.all([g('/api/alunos'), g('/api/turmas')]);
      return {alunos:a.alunos, turmas:t.turmas};
    }
    if(P.aba==='atividades'){
      const [a, t] = await Promise.all([g('/api/atividades'), g('/api/turmas')]);
      return {atividades:a.atividades, turmas:t.turmas};
    }
    if(P.aba==='cronograma'){
      const [a, t] = await Promise.all([g('/api/aulas'), g('/api/turmas')]);
      return {aulas:a.aulas, turmas:t.turmas};
    }
    if(P.aba==='treino'){
      const turmas = (await g('/api/turmas')).turmas;
      if(!turmas.some(t=>t.id===P.treinoTurma)) P.treinoTurma = turmas.length ? turmas[0].id : null;
      const treino = P.treinoTurma==null ? null : await g(`/api/treino/turmas/${P.treinoTurma}`);
      return {treinoTurmas:turmas, treino};
    }
    return {};
  }
  if(P.det && P.det.tipo==='atividade') return {atividade:(await g(`/api/atividades/${P.det.id}`)).atividade};
  const [t, au, at] = await Promise.all([g('/api/turmas'), g('/api/aulas'), g('/api/atividades')]);
  return {turmas:t.turmas, aulas:au.aulas, atividades:at.atividades};
}

/* Executa uma ação, mostra o aviso e recarrega a tela. */
async function acao(fn, okHtml){
  try{
    const r = await fn();
    avisar('ok', typeof okHtml==='function' ? okHtml(r) : okHtml);
  }catch(e){ erro(e); render(); return false; }
  await carregar(false);
  render();
  return true;
}

/* ---------- login e senha ---------- */
P.entrar = async function(form){
  const f = lerForm(form);
  if(f.servidor!==undefined){
    const s = f.servidor.trim();
    if(s) localStorage.setItem(CHAVE_SERVIDOR, s); else localStorage.removeItem(CHAVE_SERVIDOR);
  }
  const btn = form.querySelector('button[type=submit]');
  btn.disabled = true; btn.textContent = 'Entrando…';
  try{
    const r = await api('POST','/api/login',{usuario:f.usuario, senha:f.senha});
    localStorage.setItem(CHAVE_TOKEN, r.token);
    P.usuario = r.usuario; P.aviso = null;
    if(P.usuario.trocar_senha){ view='p-senha'; render(); return; }
    aoEntrar();
    P.ir(P.usuario.papel==='professor' ? 'turmas' : 'inicio');
  }catch(e){
    erro(e); render();
  }
};
P.mostrarServidor = function(){ P.verServidor = true; render(); };
P.estudarSemEntrar = function(){ P.aviso = null; view='home'; render(); };
P.sair = async function(){
  try{ await enviarTreino(); }catch(e){}
  try{ await api('POST','/api/logout',{}); }catch(e){}
  sairLocal(); P.aviso = null; view='p-login'; render();
};
P.trocarSenha = async function(form){
  const f = lerForm(form);
  if(f.nova!==f.repetir){ avisar('erro','As duas senhas novas não conferem.'); render(); return; }
  try{
    await api('POST','/api/eu/senha',{atual:f.atual, nova:f.nova});
    P.usuario.trocar_senha = false;
    avisar('ok','Senha trocada.');
    if(view==='p-senha'){ aoEntrar(); P.ir(P.usuario.papel==='professor' ? 'turmas' : 'inicio'); }
    else render();
  }catch(e){ erro(e); render(); }
};

function caixaAviso(){
  if(!P.aviso) return '';
  return `<div class="paviso ${P.aviso.tipo}"><div>${P.aviso.html}</div><button class="pfechar" onclick="P.fecharAviso()" aria-label="Fechar">×</button></div>`;
}

function renderLogin(){
  const comoArquivo = !/^https?:$/.test(location.protocol);
  const precisaServidor = comoArquivo && (apiBase()===null || P.verServidor);
  return `
  <div class="top"><div class="brand"><div class="seal">日</div><div><h1>みんなの学習</h1><div class="sub">curso de japonês — Minna no Nihongo</div></div></div></div>
  <div class="panel plogin">
    <h2>Entrar</h2>
    <div class="desc">Use o usuário e a senha que o professor passou para você.</div>
    ${caixaAviso()}
    <form onsubmit="event.preventDefault();P.entrar(this)">
      <label class="pcampo">Usuário<input name="usuario" autocomplete="username" autocapitalize="off" spellcheck="false" required></label>
      <label class="pcampo">Senha<input name="senha" type="password" autocomplete="current-password" required></label>
      ${precisaServidor?`<label class="pcampo">Endereço do servidor<input name="servidor" placeholder="https://… ou http://192.168.0.10:8000" value="${h(localStorage.getItem(CHAVE_SERVIDOR)||'')}" autocapitalize="off" spellcheck="false"></label>`:''}
      <button class="cta" type="submit">Entrar</button>
    </form>
    <div class="plinks">
      <button class="smallbtn" onclick="P.estudarSemEntrar()">Estudar sem entrar</button>
      ${comoArquivo && !precisaServidor?`<button class="smallbtn" onclick="P.mostrarServidor()">Trocar servidor</button>`:''}
    </div>
  </div>`;
}

function formSenha(){
  return `
  <form onsubmit="event.preventDefault();P.trocarSenha(this)">
    <label class="pcampo">Senha atual<input name="atual" type="password" autocomplete="current-password" required></label>
    <label class="pcampo">Nova senha (mínimo 8 caracteres)<input name="nova" type="password" autocomplete="new-password" minlength="8" required></label>
    <label class="pcampo">Repita a nova senha<input name="repetir" type="password" autocomplete="new-password" minlength="8" required></label>
    <button class="cta" type="submit">Salvar nova senha</button>
  </form>`;
}

function renderSenhaObrigatoria(){
  return `
  <div class="top"><div class="brand"><div class="seal">日</div><div><h1>みんなの学習</h1></div></div>
    <button class="backbtn" onclick="P.sair()">Sair</button></div>
  <div class="panel plogin">
    <h2>Crie sua senha</h2>
    <div class="desc">Olá, ${h(P.usuario.nome)}! No primeiro acesso, troque a senha temporária por uma só sua.</div>
    ${caixaAviso()}
    ${formSenha()}
  </div>`;
}

/* ---------- casca do painel ---------- */
function renderPortal(){
  if(view==='p-login') return renderLogin();
  if(view==='p-senha') return renderSenhaObrigatoria();
  const prof = P.usuario.papel==='professor';
  const abas = prof
    ? [['turmas','Turmas'],['alunos','Alunos'],['atividades','Atividades e notas'],['treino','Treino'],['cronograma','Cronograma'],['conta','Conta'],['estudar','Estudar']]
    : [['inicio','Início'],['atividades','Atividades'],['notas','Notas'],['cronograma','Cronograma'],['conta','Conta'],['estudar','Estudar']];
  let corpo;
  if(P.carregando && !Object.keys(P.d).length) corpo = '<div class="desc">Carregando…</div>';
  else if(P.aba==='conta') corpo = `<div class="panel"><h2>Trocar senha</h2><div class="desc">Entrou como <b>${h(P.usuario.usuario)}</b>.</div>${formSenha()}</div>`;
  else if(prof) corpo = renderProfessor();
  else corpo = renderAluno();
  return `
  <div class="top">
    <div class="brand"><div class="seal">日</div><div><h1>みんなの学習</h1><div class="sub">${prof?'Professor':'Aluno'} · ${h(P.usuario.nome)}</div></div></div>
    <button class="backbtn" onclick="P.sair()">Sair</button>
  </div>
  <nav class="pabas">${abas.map(([k,n])=>`<button class="${P.aba===k?'ativa':''}" onclick="P.ir('${k}')">${n}</button>`).join('')}</nav>
  ${caixaAviso()}
  ${corpo}`;
}
window.renderPortal = renderPortal;

/* Botão no topo das telas de estudo: volta para o painel, ou leva ao login. */
function portalTopoBtn(){
  if(P.usuario) return `<button class="backbtn" onclick="irPainel()">← Painel</button>`;
  return `<button class="backbtn" onclick="view='p-login';render()">Entrar</button>`;
}
window.portalTopoBtn = portalTopoBtn;
window.irPainel = irPainel;

/* ============================================================
   PROFESSOR
   ============================================================ */
function renderProfessor(){
  if(P.det && P.det.tipo==='turma' && P.d.turma) return profTurma();
  if(P.det && P.det.tipo==='atividade' && P.d.atividade) return profAtividade();
  if(P.det && P.det.tipo==='treino-aluno' && P.d.treinoAluno) return profTreinoAluno();
  if(P.aba==='treino' && P.d.treinoTurmas) return profTreino();
  if(P.aba==='turmas' && P.d.turmas) return profTurmas();
  if(P.aba==='alunos' && P.d.alunos) return profAlunos();
  if(P.aba==='atividades' && P.d.atividades) return profAtividades();
  if(P.aba==='cronograma' && P.d.aulas) return profCronograma();
  return '<div class="desc">Carregando…</div>';
}

/* ---------- turmas ---------- */
function formTurma(t){
  t = t || {};
  return `
  <form onsubmit="event.preventDefault();P.salvarTurma(this, ${t.id||'null'})">
    <label class="pcampo">Nome da turma<input name="nome" value="${h(t.nome)}" maxlength="120" required placeholder="Ex.: Básico 1 — terças"></label>
    <label class="pcampo">Descrição<textarea name="descricao" rows="2" maxlength="2000">${h(t.descricao)}</textarea></label>
    <label class="pcampo">Link da aula (Meet, Zoom, Discord…)<input name="link_aula" type="url" value="${h(t.link_aula)}" placeholder="https://"></label>
    <label class="pcampo">Link do chat do grupo (Discord)<input name="link_chat" type="url" value="${h(t.link_chat)}" placeholder="https://discord.gg/…"></label>
    <div class="rowbtns"><button class="cta pcurto" type="submit">${t.id?'Salvar turma':'Criar turma'}</button>
    ${t.id?'<button class="smallbtn" type="button" onclick="P.cancelarEdicao()">Cancelar</button>':''}</div>
  </form>`;
}
P.salvarTurma = function(form, id){
  const f = lerForm(form);
  acao(()=> id ? api('PATCH',`/api/turmas/${id}`,f) : api('POST','/api/turmas',f), id?'Turma salva.':`Turma <b>${h(f.nome)}</b> criada.`)
    .then(ok=>{ if(ok && id){ P.editando=null; render(); } });
};
P.excluirTurma = function(id, nome){
  if(!confirm(`Excluir a turma "${nome}"? As aulas, atividades e notas dela também serão apagadas.`)) return;
  P.det = null;
  acao(()=>api('DELETE',`/api/turmas/${id}`), 'Turma excluída.');
};

function profTurmas(){
  const turmas = P.d.turmas;
  return `
  <div class="panel">
    <details class="pnovo" ${turmas.length?'':'open'}><summary>＋ Nova turma</summary>${formTurma()}</details>
    ${turmas.length?'':'<div class="desc">Nenhuma turma ainda. Crie a primeira acima.</div>'}
    <div class="plista">
    ${turmas.map(t=>`
      <button class="pitemlista" onclick="P.abrir('turma', ${t.id})">
        <div><b>${h(t.nome)}</b><div class="pmeta">${t.total_alunos} aluno${t.total_alunos===1?'':'s'}${t.link_chat?' · chat do grupo':''}${t.link_aula?' · link da aula':''}</div></div>
        <span class="pseta">→</span>
      </button>`).join('')}
    </div>
  </div>`;
}

function profTurma(){
  const t = P.d.turma, membros = new Set(t.alunos.map(a=>a.id));
  const futuras = P.d.aulas.filter(a=>new Date(a.inicio).getTime()+a.duracao_min*60000 > Date.now()).slice(0,4);
  return `
  <div class="rowbtns"><button class="smallbtn" onclick="P.voltar()">← Turmas</button></div>
  <div class="panel">
    ${P.editando && P.editando.tipo==='turma' ? `<h2>Editar turma</h2>${formTurma(t)}` : `
    <div class="pcabeca"><h2>${h(t.nome)}</h2>
      <div class="rowbtns"><button class="smallbtn" onclick="P.editar('turma', ${t.id})">Editar</button>
      <button class="smallbtn pperigo" onclick="P.excluirTurma(${t.id}, this.dataset.nome)" data-nome="${h(t.nome)}">Excluir</button></div></div>
    ${t.descricao?`<p class="ptexto">${h(t.descricao)}</p>`:''}
    <div class="rowbtns">${linkBtn(t.link_aula,'🎥 Link da aula')}${linkBtn(t.link_chat,'💬 Chat do grupo')}
      <button class="smallbtn" onclick="P.verTreinoTurma(${t.id})">📈 Treino da turma</button>
      ${!t.link_aula&&!t.link_chat?'<span class="pmeta">Sem links. Use Editar para adicionar o link da aula e do Discord.</span>':''}</div>`}
  </div>

  <div class="panel">
    <h3>Alunos da turma</h3>
    ${P.d.alunos.length ? `
    <form onsubmit="event.preventDefault();P.salvarMembros(this, ${t.id})">
      <div class="pchecks">${P.d.alunos.map(a=>`<label><input type="checkbox" name="a" value="${a.id}" ${membros.has(a.id)?'checked':''}> ${h(a.nome)} <span class="pmeta">${h(a.usuario)}</span></label>`).join('')}</div>
      <button class="cta pcurto" type="submit">Salvar alunos da turma</button>
    </form>` : `<div class="desc">Cadastre alunos na aba <a href="#" onclick="P.ir('alunos');return false">Alunos</a>.</div>`}
  </div>

  <div class="panel">
    <h3>Próximas aulas</h3>
    ${futuras.length ? futuras.map(linhaAula).join('') : '<div class="desc">Nenhuma aula marcada. Marque na aba Cronograma.</div>'}
  </div>

  <div class="panel">
    <h3>Boletim</h3>
    ${tabelaBoletim(P.d.boletim)}
  </div>`;
}
P.salvarMembros = function(form, id){
  const ids = [...form.querySelectorAll('input[name=a]:checked')].map(i=>Number(i.value));
  acao(()=>api('PUT',`/api/turmas/${id}/alunos`,{aluno_ids:ids}), 'Alunos da turma salvos.');
};

function mediaPct(notas){ // notas: [{nota, max}]
  const soma = notas.reduce((s,n)=>s+n.nota,0), max = notas.reduce((s,n)=>s+n.max,0);
  return max ? Math.round(soma/max*100) : null;
}

function tabelaBoletim(b){
  if(!b.alunos.length) return '<div class="desc">A turma ainda não tem alunos.</div>';
  if(!b.atividades.length) return '<div class="desc">Nenhuma atividade nesta turma ainda.</div>';
  const nota = {}; b.notas.forEach(n=>nota[n.atividade_id+':'+n.aluno_id]=n.nota);
  return `<div class="ptabelawrap"><table class="ptabela">
    <thead><tr><th>Aluno</th>${b.atividades.map(a=>`<th title="${h(a.titulo)}"><span class="ptipo ${a.tipo}">${TIPOS[a.tipo][0]}</span> ${h(a.titulo.length>14?a.titulo.slice(0,13)+'…':a.titulo)}</th>`).join('')}<th>Média</th></tr></thead>
    <tbody>${b.alunos.map(al=>{
      const feitas = [];
      const cels = b.atividades.map(a=>{
        if(!(b.atribuicoes[a.id]||[]).includes(al.id)) return '<td class="pmeta">n/a</td>';
        const n = nota[a.id+':'+al.id];
        if(n!=null) feitas.push({nota:n, max:a.nota_maxima});
        return `<td>${n!=null?fmtNota(n)+'<span class="pmeta">/'+fmtNota(a.nota_maxima)+'</span>':'<span class="pmeta">—</span>'}</td>`;
      }).join('');
      const m = mediaPct(feitas);
      return `<tr><td>${h(al.nome)}</td>${cels}<td><b>${m==null?'—':m+'%'}</b></td></tr>`;
    }).join('')}</tbody></table></div>
    <div class="pmeta">Média = soma das notas ÷ soma das notas máximas das atividades já corrigidas.</div>`;
}

/* ---------- alunos ---------- */
function profAlunos(){
  const {alunos, turmas} = P.d;
  return `
  <div class="panel">
    <details class="pnovo" ${alunos.length?'':'open'}><summary>＋ Novo aluno</summary>
      <form onsubmit="event.preventDefault();P.criarAluno(this)">
        <label class="pcampo">Nome<input name="nome" maxlength="120" required></label>
        <label class="pcampo">Usuário (para entrar)<input name="usuario" pattern="[a-z0-9._\\-]{3,32}" title="3 a 32 caracteres: letras minúsculas, números, ponto, hífen ou sublinhado" autocapitalize="off" spellcheck="false" required placeholder="ex.: ana.souza"></label>
        ${turmas.length?`<label class="pcampo">Turma<select name="turma_id">${opcoesTurma(turmas,null,'Sem turma por enquanto')}</select></label>`:''}
        <button class="cta pcurto" type="submit">Cadastrar aluno</button>
        <div class="pmeta">O app gera uma senha temporária. O aluno troca por uma dele no primeiro acesso.</div>
      </form>
    </details>
    ${alunos.length?'':'<div class="desc">Nenhum aluno cadastrado ainda.</div>'}
    <div class="plista">
    ${alunos.map(a=>`
      <div class="pitemlista pestatico">
        <div><b>${h(a.nome)}</b> <span class="pmeta">${h(a.usuario)}</span>
          <div class="pmeta">${a.turmas.length?a.turmas.map(t=>h(t.nome)).join(', '):'sem turma'}${a.trocar_senha?' · ainda não fez o primeiro acesso':''}</div></div>
        <div class="rowbtns pacoes">
          <button class="smallbtn" onclick="P.renomearAluno(${a.id}, this.dataset.nome)" data-nome="${h(a.nome)}">Renomear</button>
          <button class="smallbtn" onclick="P.novaSenha(${a.id}, this.dataset.nome)" data-nome="${h(a.nome)}">Nova senha</button>
          <button class="smallbtn pperigo" onclick="P.excluirAluno(${a.id}, this.dataset.nome)" data-nome="${h(a.nome)}">Excluir</button>
        </div>
      </div>`).join('')}
    </div>
  </div>`;
}
function avisoSenha(nome, usuario, senha){
  return `Passe para <b>${h(nome)}</b>: usuário <code>${h(usuario)}</code> e senha temporária <code>${h(senha)}</code>. Ela não aparece de novo; ${h(nome.split(' ')[0])} cria a própria senha no primeiro acesso.`;
}
P.criarAluno = function(form){
  const f = lerForm(form);
  if(f.turma_id==='') delete f.turma_id;
  acao(()=>api('POST','/api/alunos',f), r=>avisoSenha(r.aluno.nome, r.aluno.usuario, r.senha_temporaria));
};
P.renomearAluno = function(id, nome){
  const novo = prompt('Novo nome:', nome);
  if(!novo || novo.trim()===nome) return;
  acao(()=>api('PATCH',`/api/alunos/${id}`,{nome:novo}), 'Nome atualizado.');
};
P.novaSenha = function(id, nome){
  if(!confirm(`Gerar uma nova senha temporária para ${nome}? A senha atual deixa de funcionar.`)) return;
  const al = (P.d.alunos||[]).find(a=>a.id===id) || {usuario:''};
  acao(()=>api('POST',`/api/alunos/${id}/redefinir-senha`,{}), r=>avisoSenha(nome, al.usuario, r.senha_temporaria));
};
P.excluirAluno = function(id, nome){
  if(!confirm(`Excluir ${nome}? As entregas e notas dele também serão apagadas.`)) return;
  acao(()=>api('DELETE',`/api/alunos/${id}`), 'Aluno excluído.');
};

/* ---------- atividades, tarefas e provas ---------- */
function chipsTurma(turmas){
  if(turmas.length<2) return '';
  return `<div class="chiprow">${chip('Todas', P.filtroTurma==null, 'P.filtrar(null)')}${turmas.map(t=>chip(h(t.nome), P.filtroTurma===t.id, `P.filtrar(${t.id})`)).join('')}</div>`;
}

function formAtividade(a, turmas){
  a = a || {tipo:'tarefa', nota_maxima:10, turma_id:P.filtroTurma};
  if(!turmas.length) return '<div class="desc">Crie uma turma antes de lançar atividades.</div>';
  return `
  <form onsubmit="event.preventDefault();P.salvarAtividade(this, ${a.id||'null'})">
    <div class="pduas">
      <label class="pcampo">Tipo<select name="tipo">${Object.entries(TIPOS).map(([k,n])=>`<option value="${k}" ${a.tipo===k?'selected':''}>${n}</option>`).join('')}</select></label>
      <label class="pcampo">Turma<select name="turma_id" required>${opcoesTurma(turmas, a.turma_id)}</select></label>
    </div>
    <label class="pcampo">Título<input name="titulo" value="${h(a.titulo)}" maxlength="200" required placeholder="Ex.: Exercícios da lição 3"></label>
    <div class="pduas">
      <label class="pcampo">Lição<select name="licao">${opcoesLicao(a.licao)}</select></label>
      <label class="pcampo">Nota máxima<input name="nota_maxima" type="number" min="0.5" step="0.5" value="${h(a.nota_maxima)}"></label>
    </div>
    <label class="pcampo">Prazo<input name="prazo" type="datetime-local" value="${paraInput(a.prazo)}"></label>
    <label class="pcampo">Link do material (opcional)<input name="link_material" type="url" value="${h(a.link_material)}" placeholder="https://"></label>
    <label class="pcampo">Instruções<textarea name="descricao" rows="4" maxlength="10000">${h(a.descricao)}</textarea></label>
    <div class="rowbtns"><button class="cta pcurto" type="submit">${a.id?'Salvar':'Lançar para a turma'}</button>
    ${a.id?'<button class="smallbtn" type="button" onclick="P.cancelarEdicao()">Cancelar</button>':''}</div>
    ${a.id?'':'<div class="pmeta">Vai para a turma toda. Para mandar só para alguns alunos, abra a atividade depois de criar.</div>'}
  </form>`;
}
P.salvarAtividade = function(form, id){
  const f = lerForm(form);
  f.prazo = deInput(f.prazo);
  acao(()=> id ? api('PATCH',`/api/atividades/${id}`,f) : api('POST','/api/atividades',f),
    id ? 'Atividade salva.' : `${TIPOS[f.tipo]} <b>${h(f.titulo)}</b> lançada.`)
    .then(ok=>{ if(ok && id){ P.editando=null; render(); } });
};

function statusPrazo(prazo){
  if(!prazo) return 'sem prazo';
  const atrasado = new Date(prazo) < new Date();
  return `${atrasado?'prazo encerrado':'prazo'} ${fmtDataHora(prazo)}`;
}

function profAtividades(){
  const {atividades, turmas} = P.d;
  const lista = atividades.filter(a=>P.filtroTurma==null || a.turma_id===P.filtroTurma);
  return `
  <div class="panel">
    <details class="pnovo" ${atividades.length?'':'open'}><summary>＋ Nova atividade, tarefa ou prova</summary>${formAtividade(null, turmas)}</details>
    ${chipsTurma(turmas)}
    ${lista.length?'':'<div class="desc">Nenhuma atividade aqui ainda.</div>'}
    <div class="plista">
    ${lista.map(a=>`
      <button class="pitemlista" onclick="P.abrir('atividade', ${a.id})">
        <div><span class="ptipo ${a.tipo}">${TIPOS[a.tipo]}</span> <b>${h(a.titulo)}</b>
          <div class="pmeta">${h(a.turma_nome)}${a.licao?' · lição '+a.licao:''} · ${statusPrazo(a.prazo)}</div>
          <div class="pmeta">${a.total_entregas}/${a.total_alunos} entregaram · ${a.total_corrigidas}/${a.total_alunos} com nota</div></div>
        <span class="pseta">→</span>
      </button>`).join('')}
    </div>
  </div>`;
}

function profAtividade(){
  const a = P.d.atividade, recebem = a.alunos.filter(x=>x.recebe);
  const soAlguns = a.so_alunos.length>0;
  return `
  <div class="rowbtns"><button class="smallbtn" onclick="P.voltar()">← Atividades</button></div>
  <div class="panel">
    ${P.editando && P.editando.tipo==='atividade' ? `<h2>Editar</h2>${formAtividade(a, P.d.turmas)}` : `
    <div class="pcabeca"><div><span class="ptipo ${a.tipo}">${TIPOS[a.tipo]}</span><h2>${h(a.titulo)}</h2></div>
      <div class="rowbtns"><button class="smallbtn" onclick="P.editar('atividade', ${a.id})">Editar</button>
      <button class="smallbtn pperigo" onclick="P.excluirAtividade(${a.id}, this.dataset.nome)" data-nome="${h(a.titulo)}">Excluir</button></div></div>
    <div class="pmeta">${h(a.turma_nome)}${a.licao?' · lição '+a.licao:''} · ${statusPrazo(a.prazo)} · nota máxima ${fmtNota(a.nota_maxima)}</div>
    ${a.descricao?`<p class="ptexto">${h(a.descricao)}</p>`:''}
    ${linkBtn(a.link_material,'📎 Material')}`}
  </div>

  <div class="panel">
    <h3>Quem recebe</h3>
    <form onsubmit="event.preventDefault();P.salvarAtribuicao(this, ${a.id})">
      <div class="chiprow">
        <label class="pradio"><input type="radio" name="modo" value="turma" ${soAlguns?'':'checked'} onchange="this.form.querySelector('.pchecks').hidden=true"> Turma toda</label>
        <label class="pradio"><input type="radio" name="modo" value="alguns" ${soAlguns?'checked':''} onchange="this.form.querySelector('.pchecks').hidden=false"> Só alguns alunos</label>
      </div>
      <div class="pchecks" ${soAlguns?'':'hidden'}>${a.alunos.map(x=>`<label><input type="checkbox" name="a" value="${x.id}" ${a.so_alunos.includes(x.id)?'checked':''}> ${h(x.nome)}</label>`).join('') || '<span class="pmeta">A turma não tem alunos.</span>'}</div>
      <button class="smallbtn" type="submit">Salvar quem recebe</button>
    </form>
  </div>

  <div class="panel">
    <h3>Entregas e notas</h3>
    ${recebem.length?'':'<div class="desc">Ninguém recebe esta atividade ainda.</div>'}
    ${recebem.map(x=>{
      const e = x.entrega || {};
      return `
      <form class="pentrega" onsubmit="event.preventDefault();P.darNota(this, ${a.id}, ${x.id})">
        <div class="pcabeca"><b>${h(x.nome)}</b><span class="pmeta">${e.entregue_em?'entregou '+fmtDataHora(e.entregue_em)+(a.prazo&&e.entregue_em>a.prazo?' (atrasado)':''):'não entregou pelo app'}</span></div>
        ${e.resposta?`<div class="presposta">${h(e.resposta)}</div>`:''}
        <div class="pnota">
          <label class="pcampo">Nota (0 a ${fmtNota(a.nota_maxima)})<input name="nota" type="number" min="0" max="${a.nota_maxima}" step="0.1" value="${e.nota==null?'':e.nota}"></label>
          <label class="pcampo pcresce">Comentário<input name="comentario" value="${h(e.comentario)}" maxlength="5000"></label>
          <button class="smallbtn" type="submit">Salvar</button>
        </div>
      </form>`;}).join('')}
  </div>`;
}
P.salvarAtribuicao = function(form, id){
  const alguns = form.querySelector('input[name=modo]:checked').value==='alguns';
  const ids = alguns ? [...form.querySelectorAll('input[name=a]:checked')].map(i=>Number(i.value)) : [];
  if(alguns && !ids.length){ avisar('erro','Marque pelo menos um aluno, ou escolha "Turma toda".'); render(); return; }
  acao(()=>api('PATCH',`/api/atividades/${id}`,{so_alunos:ids}), 'Quem recebe foi atualizado.');
};
P.darNota = function(form, atividadeId, alunoId){
  const f = lerForm(form);
  acao(()=>api('PUT',`/api/atividades/${atividadeId}/notas/${alunoId}`,{nota:f.nota===''?null:f.nota, comentario:f.comentario}), 'Nota salva.');
};
P.excluirAtividade = function(id, nome){
  if(!confirm(`Excluir "${nome}"? As entregas e notas dela também serão apagadas.`)) return;
  P.det = null;
  acao(()=>api('DELETE',`/api/atividades/${id}`), 'Atividade excluída.');
};

/* ---------- cronograma ---------- */
function linhaAula(a, comAcoes){
  const fim = new Date(new Date(a.inicio).getTime()+a.duracao_min*60000);
  const agoraMs = Date.now(), acontecendo = new Date(a.inicio).getTime()<=agoraMs && agoraMs<fim.getTime();
  return `
  <div class="paula ${acontecendo?'agora':''}">
    <div class="pquando"><b>${fmtHora(a.inicio)}</b><span>${a.duracao_min} min</span></div>
    <div class="pcresce">
      <div><b>${h(a.titulo||'Aula')}</b>${a.licao?` <span class="pmeta">· lição ${a.licao}</span>`:''} ${acontecendo?'<span class="ptipo prova">agora</span>':''}</div>
      <div class="pmeta">${h(a.turma_nome)}</div>
      ${a.observacoes?`<div class="pmeta">${h(a.observacoes)}</div>`:''}
      <div class="rowbtns pacoes">${linkBtn(a.link_efetivo,'🎥 Entrar na aula','smallbtn')}${linkBtn(a.link_chat,'💬 Chat do grupo','smallbtn')}
      ${comAcoes?`<button class="smallbtn" onclick="P.editar('aula', ${a.id})">Editar</button><button class="smallbtn pperigo" onclick="P.excluirAula(${a.id})">Excluir</button>`:''}</div>
    </div>
  </div>`;
}

function listaAulasPorDia(aulas, comAcoes){
  let dia = '', s = '';
  aulas.forEach(a=>{
    const d = fmtData(a.inicio);
    if(d!==dia){ s += `<div class="grouplabel">${h(d)}</div>`; dia = d; }
    s += linhaAula(a, comAcoes);
  });
  return s;
}

function separarAulas(aulas){
  const agoraMs = Date.now();
  const futuras = aulas.filter(a=>new Date(a.inicio).getTime()+a.duracao_min*60000 > agoraMs);
  const passadas = aulas.filter(a=>new Date(a.inicio).getTime()+a.duracao_min*60000 <= agoraMs).reverse();
  return {futuras, passadas};
}

function formAula(a, turmas){
  const nova = !a;
  a = a || {duracao_min:60, turma_id:P.filtroTurma};
  if(!turmas.length) return '<div class="desc">Crie uma turma antes de montar o cronograma.</div>';
  return `
  <form onsubmit="event.preventDefault();P.salvarAula(this, ${a.id||'null'})">
    <div class="pduas">
      <label class="pcampo">Turma<select name="turma_id" required>${opcoesTurma(turmas, a.turma_id)}</select></label>
      <label class="pcampo">Data e hora<input name="inicio" type="datetime-local" value="${paraInput(a.inicio)}" required></label>
    </div>
    <div class="pduas">
      <label class="pcampo">Tema<input name="titulo" value="${h(a.titulo)}" maxlength="200" placeholder="Ex.: Lição 4 — horas e dias"></label>
      <label class="pcampo">Lição<select name="licao">${opcoesLicao(a.licao)}</select></label>
    </div>
    <div class="pduas">
      <label class="pcampo">Duração (min)<input name="duracao_min" type="number" min="5" max="600" value="${h(a.duracao_min)}"></label>
      ${nova?`<label class="pcampo">Repetir toda semana por<select name="repetir_semanas">${[1,2,4,8,12,16,20,24].map(n=>`<option value="${n}">${n===1?'só esta aula':n+' semanas'}</option>`).join('')}</select></label>`:''}
    </div>
    <label class="pcampo">Link desta aula (deixe vazio para usar o da turma)<input name="link_aula" type="url" value="${h(a.link_aula)}" placeholder="https://"></label>
    <label class="pcampo">Observações<input name="observacoes" value="${h(a.observacoes)}" maxlength="2000"></label>
    <div class="rowbtns"><button class="cta pcurto" type="submit">${nova?'Marcar aula':'Salvar aula'}</button>
    ${nova?'':'<button class="smallbtn" type="button" onclick="P.cancelarEdicao()">Cancelar</button>'}</div>
  </form>`;
}
P.salvarAula = function(form, id){
  const f = lerForm(form);
  f.inicio = deInput(f.inicio);
  acao(()=> id ? api('PATCH',`/api/aulas/${id}`,f) : api('POST','/api/aulas',f),
    r=> id ? 'Aula salva.' : (r.ids.length>1 ? `${r.ids.length} aulas marcadas.` : 'Aula marcada.'))
    .then(ok=>{ if(ok && id){ P.editando=null; render(); } });
};
P.excluirAula = function(id){
  if(!confirm('Excluir esta aula do cronograma?')) return;
  acao(()=>api('DELETE',`/api/aulas/${id}`), 'Aula excluída.');
};

function profCronograma(){
  const {aulas, turmas} = P.d;
  const editando = P.editando && P.editando.tipo==='aula' ? aulas.find(a=>a.id===P.editando.id) : null;
  const {futuras, passadas} = separarAulas(aulas.filter(a=>P.filtroTurma==null || a.turma_id===P.filtroTurma));
  return `
  <div class="panel">
    ${editando ? `<h2>Editar aula</h2>${formAula(editando, turmas)}` :
      `<details class="pnovo" ${aulas.length?'':'open'}><summary>＋ Marcar aula</summary>${formAula(null, turmas)}</details>`}
  </div>
  <div class="panel">
    ${chipsTurma(turmas)}
    ${futuras.length ? listaAulasPorDia(futuras, true) : '<div class="desc">Nenhuma aula futura marcada.</div>'}
    ${passadas.length?`<details class="pnovo"><summary>Aulas passadas (${passadas.length})</summary>${listaAulasPorDia(passadas, true)}</details>`:''}
  </div>`;
}

/* ============================================================
   ALUNO
   ============================================================ */
function situacao(a){
  const e = a.entrega;
  if(e && e.nota!=null) return {cls:'ok', txt:`nota ${fmtNota(e.nota)}/${fmtNota(a.nota_maxima)}`};
  if(e && e.entregue_em) return {cls:'mid', txt:'entregue, aguardando nota'};
  if(a.prazo && new Date(a.prazo)<new Date()) return {cls:'no', txt:'prazo encerrado'};
  return {cls:'pend', txt:'pendente'};
}

function renderAluno(){
  if(P.det && P.det.tipo==='atividade' && P.d.atividade) return alunoAtividade();
  if(!P.d.atividades) return '<div class="desc">Carregando…</div>';
  if(P.aba==='inicio') return alunoInicio();
  if(P.aba==='atividades') return alunoAtividades();
  if(P.aba==='notas') return alunoNotas();
  if(P.aba==='cronograma') return alunoCronograma();
  return '';
}

function alunoInicio(){
  const {turmas, aulas, atividades} = P.d;
  const {futuras} = separarAulas(aulas);
  const prox = futuras[0];
  const pend = atividades.filter(a=>situacao(a).cls==='pend');
  return `
  <div class="panel pdestaque">
    <div class="eyebrow">Próxima aula</div>
    ${prox ? `
      <h2>${h(prox.titulo||'Aula')}${prox.licao?` <span class="pmeta">· lição ${prox.licao}</span>`:''}</h2>
      <div class="desc">${h(fmtData(prox.inicio))}, ${fmtHora(prox.inicio)} · ${h(prox.turma_nome)}</div>
      ${prox.observacoes?`<p class="ptexto">${h(prox.observacoes)}</p>`:''}
      <div class="rowbtns">${linkBtn(prox.link_efetivo,'🎥 Entrar na aula')}${linkBtn(prox.link_chat,'💬 Chat do grupo')}</div>`
    : '<div class="desc">Nenhuma aula marcada por enquanto.</div>'}
  </div>

  <div class="panel">
    <h3>Para fazer</h3>
    ${pend.length ? `<div class="plista">${pend.map(itemAtividadeAluno).join('')}</div>` : '<div class="desc">Nada pendente. お疲れさま！</div>'}
  </div>

  <div class="panel">
    <h3>Minhas turmas</h3>
    ${turmas.length ? turmas.map(t=>`
      <div class="pitemlista pestatico"><div><b>${h(t.nome)}</b>${t.descricao?`<div class="pmeta">${h(t.descricao)}</div>`:''}</div>
      <div class="rowbtns pacoes">${linkBtn(t.link_aula,'🎥 Aula','smallbtn')}${linkBtn(t.link_chat,'💬 Chat do grupo','smallbtn')}</div></div>`).join('')
      : '<div class="desc">Você ainda não está em nenhuma turma.</div>'}
  </div>

  <button class="modcard mod-mix" style="width:100%" onclick="P.ir('estudar')">
    <div class="tab">全</div><h3>Estudar</h3><p>Hiragana, katakana, vocabulário das lições e partículas. Seu treino fica salvo na sua conta, e o professor acompanha o que você praticou.</p>
  </button>`;
}

function itemAtividadeAluno(a){
  const s = situacao(a);
  return `
  <button class="pitemlista" onclick="P.abrir('atividade', ${a.id})">
    <div><span class="ptipo ${a.tipo}">${TIPOS[a.tipo]}</span> <b>${h(a.titulo)}</b>
      <div class="pmeta">${h(a.turma_nome)}${a.licao?' · lição '+a.licao:''} · ${a.prazo?'até '+fmtDataHora(a.prazo):'sem prazo'}</div></div>
    <span class="psit ${s.cls}">${s.txt}</span>
  </button>`;
}

function alunoAtividades(){
  const lista = P.d.atividades;
  const abertas = lista.filter(a=>!(a.entrega && a.entrega.nota!=null));
  const corrigidas = lista.filter(a=>a.entrega && a.entrega.nota!=null);
  return `
  <div class="panel">
    ${lista.length?'':'<div class="desc">Nenhuma atividade ainda.</div>'}
    ${abertas.length?`<div class="plista">${abertas.map(itemAtividadeAluno).join('')}</div>`:''}
    ${corrigidas.length?`<div class="grouplabel">Corrigidas</div><div class="plista">${corrigidas.map(itemAtividadeAluno).join('')}</div>`:''}
  </div>`;
}

function alunoAtividade(){
  const a = P.d.atividade, e = a.entrega || {}, corrigida = e.nota!=null;
  return `
  <div class="rowbtns"><button class="smallbtn" onclick="P.voltar()">← Voltar</button></div>
  <div class="panel">
    <span class="ptipo ${a.tipo}">${TIPOS[a.tipo]}</span><h2>${h(a.titulo)}</h2>
    <div class="pmeta">${h(a.turma_nome)}${a.licao?' · lição '+a.licao:''} · ${a.prazo?'até '+fmtDataHora(a.prazo):'sem prazo'} · vale ${fmtNota(a.nota_maxima)}</div>
    ${a.descricao?`<p class="ptexto">${h(a.descricao)}</p>`:''}
    ${linkBtn(a.link_material,'📎 Material')}
  </div>
  ${corrigida?`
  <div class="panel pdestaque">
    <div class="eyebrow">Nota</div>
    <h2>${fmtNota(e.nota)} <span class="pmeta">/ ${fmtNota(a.nota_maxima)}</span></h2>
    ${e.comentario?`<p class="ptexto">${h(e.comentario)}</p>`:''}
  </div>`:''}
  <div class="panel">
    <h3>Minha resposta</h3>
    ${e.entregue_em?`<div class="pmeta">Entregue ${fmtDataHora(e.entregue_em)}</div>`:''}
    ${corrigida ? (e.resposta?`<div class="presposta">${h(e.resposta)}</div>`:'<div class="desc">Sem resposta pelo app.</div>') : `
    <form onsubmit="event.preventDefault();P.entregar(this, ${a.id})">
      <label class="pcampo"><textarea name="resposta" rows="6" maxlength="20000" required placeholder="Escreva sua resposta, ou cole um link para o seu trabalho.">${h(e.resposta)}</textarea></label>
      <button class="cta pcurto" type="submit">${e.entregue_em?'Atualizar entrega':'Entregar'}</button>
      ${a.tipo==='prova'?'<div class="pmeta">Se a prova for na aula, o professor lança a nota direto.</div>':''}
    </form>`}
  </div>`;
}
P.entregar = function(form, id){
  const f = lerForm(form);
  acao(()=>api('PUT',`/api/atividades/${id}/entrega`,{resposta:f.resposta}), 'Entregue! O professor já pode ver sua resposta.');
};

function alunoNotas(){
  const {turmas, atividades} = P.d;
  const corrigidas = atividades.filter(a=>a.entrega && a.entrega.nota!=null);
  if(!corrigidas.length) return '<div class="panel"><div class="desc">Nenhuma nota ainda.</div></div>';
  return turmas.map(t=>{
    const daTurma = corrigidas.filter(a=>a.turma_id===t.id);
    if(!daTurma.length) return '';
    const m = mediaPct(daTurma.map(a=>({nota:a.entrega.nota, max:a.nota_maxima})));
    return `
    <div class="panel">
      <div class="pcabeca"><h3>${h(t.nome)}</h3><span class="pmeta">média <b>${m}%</b></span></div>
      <div class="ptabelawrap"><table class="ptabela">
        <thead><tr><th>Atividade</th><th>Tipo</th><th>Nota</th></tr></thead>
        <tbody>${daTurma.map(a=>`<tr onclick="P.abrir('atividade', ${a.id})" class="pclicavel"><td>${h(a.titulo)}</td><td>${TIPOS[a.tipo]}</td><td><b>${fmtNota(a.entrega.nota)}</b><span class="pmeta">/${fmtNota(a.nota_maxima)}</span></td></tr>`).join('')}</tbody>
      </table></div>
    </div>`;
  }).join('');
}

function alunoCronograma(){
  const {futuras, passadas} = separarAulas(P.d.aulas);
  return `
  <div class="panel">
    ${futuras.length ? listaAulasPorDia(futuras, false) : '<div class="desc">Nenhuma aula marcada por enquanto.</div>'}
    ${passadas.length?`<details class="pnovo"><summary>Aulas passadas (${passadas.length})</summary>${listaAulasPorDia(passadas, false)}</details>`:''}
  </div>`;
}

/* ============================================================
   TREINO NO SERVIDOR
   O aluno logado tem o progresso guardado no servidor. Cada resposta entra numa
   fila neste navegador e vai em lotes; se a internet cair, a fila espera.
   Quem estuda sem entrar continua só com o progresso local.
   ============================================================ */
function alunoLogado(){ return !!(P.usuario && P.usuario.papel==='aluno' && !P.usuario.trocar_senha); }

/* Chave do localStorage: cada aluno logado tem a sua cópia; sem login (ou antes de trocar
   a senha temporária), a de sempre. */
function chaveProgresso(base){
  return alunoLogado() ? base+'-u'+P.usuario.id : base;
}
const chaveFila = ()=>'nihongo-treino-fila-u'+P.usuario.id;
const chaveEnvio = ()=>'nihongo-treino-envio-u'+P.usuario.id;
function lerJson(chave, padrao){
  try{ const v = localStorage.getItem(chave); return v ? JSON.parse(v) : padrao; }catch(e){ return padrao; }
}
function gravarJson(chave, v){
  try{ if(v==null) localStorage.removeItem(chave); else localStorage.setItem(chave, JSON.stringify(v)); }catch(e){}
}
function diaLocal(){
  const d = new Date();
  return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
}
function novoLote(){
  const b = new Uint8Array(16);
  (window.crypto||{}).getRandomValues ? crypto.getRandomValues(b) : b.forEach((_,i)=>b[i]=Math.random()*256);
  return [...b].map(x=>x.toString(16).padStart(2,'0')).join('');
}

const TREINO_LOTE = 200;
let treinoTimer = null, treinoEnviando = null;

function registrarTreino(it, resultado){
  if(!alunoLogado()) return;
  const r = {item:it.id, modulo:it.module, resultado, caixa:getBox(it.id), dia:diaLocal()};
  if(it.module==='vocab') r.licao = it.licao;
  const fila = lerJson(chaveFila(), []);
  fila.push(r);
  gravarJson(chaveFila(), fila);
  clearTimeout(treinoTimer);
  if(fila.length>=20) enviarTreino();
  else treinoTimer = setTimeout(()=>enviarTreino(), 3000);
}

/* Envia o que estiver na fila. Cada lote leva um código; se a resposta se perder
   e o lote for reenviado, o servidor reconhece e não conta duas vezes. */
function enviarTreino(keepalive){
  if(!alunoLogado()) return Promise.resolve();
  clearTimeout(treinoTimer);
  if(treinoEnviando && !keepalive) return treinoEnviando;
  const base = apiBase(), token = localStorage.getItem(CHAVE_TOKEN);
  if(base===null || !token) return Promise.resolve();
  const usuarioId = P.usuario.id;
  treinoEnviando = (async ()=>{
    for(let voltas=0; voltas<50; voltas++){
      if(!P.usuario || P.usuario.id!==usuarioId) return;
      let envio = lerJson(chaveEnvio(), null);
      if(!envio){
        const fila = lerJson(chaveFila(), []);
        if(!fila.length) return;
        envio = {lote:novoLote(), respostas:fila.slice(0, TREINO_LOTE)};
        gravarJson(chaveEnvio(), envio);
        gravarJson(chaveFila(), fila.slice(TREINO_LOTE));
      }
      let r;
      try{
        r = await fetch(base+'/api/treino', {method:'POST', keepalive:!!keepalive,
          headers:{'Content-Type':'application/json', Authorization:'Bearer '+token},
          body:JSON.stringify(envio)});
      }catch(e){ return; } // sem internet: tenta de novo na próxima resposta
      if(r.ok || r.status===400) gravarJson(chaveEnvio(), null); // 400: lote inválido, não adianta reenviar
      else return; // 401, 403, 429, 5xx: guarda e tenta depois
      if(keepalive) return;
    }
  })().finally(()=>{ treinoEnviando = null; });
  return treinoEnviando;
}
addEventListener('pagehide', ()=>enviarTreino(true));
addEventListener('online', ()=>enviarTreino());

/* Respostas que ainda não chegaram ao servidor. */
function treinoPendente(){
  const envio = lerJson(chaveEnvio(), null);
  return (envio ? envio.respostas : []).concat(lerJson(chaveFila(), []));
}

/* Depois de entrar: mostra a cópia local na hora e depois traz o que está no servidor. */
async function carregarTreinoAluno(){
  await loadProgress();
  if(view!=='practice') render();
  let srv;
  try{ srv = await api('GET', '/api/treino/meu'); }catch(e){ return; }
  if(!alunoLogado()) return;
  const pend = treinoPendente();
  BOXES = Object.assign({}, srv.caixas);
  pend.forEach(r=>{ BOXES[r.item] = r.caixa; });
  STATS = {reviews: srv.revisoes + pend.length, stamps: srv.acertos + pend.filter(r=>r.resultado==='certo').length};
  saveProgress();
  if(view!=='practice') render();
  enviarTreino();
}

function avisoTreinoSalvo(){
  if(!alunoLogado()) return '';
  return '<div class="pmeta" style="margin-top:10px">Seu treino fica salvo na sua conta, e o professor acompanha o que você praticou.</div>';
}

/* ---------- professor: o que os alunos treinaram ---------- */
/* Totais calculados na hora: este arquivo carrega antes das listas do app. */
let TOTAL_LICAO = null, TOTAL_KANA = 0, TOTAL_PARTICULAS = 0;
function totaisTreino(){
  if(TOTAL_LICAO) return;
  TOTAL_LICAO = {};
  VOCAB.forEach(v=>{ TOTAL_LICAO[v.lesson] = (TOTAL_LICAO[v.lesson]||0)+1; });
  TOTAL_KANA = HIRAGANA.length + KATAKANA.length;
  TOTAL_PARTICULAS = PARTICLES.reduce((s,p)=>s+p.ex.length, 0);
}

/* O servidor guarda só o código do item; o nome vem das listas do app. */
function nomeItem(id){
  let m = /^k-(hira|kata)-(.+)$/.exec(id);
  if(m){
    const k = (m[1]==='hira'?HIRAGANA:KATAKANA).find(x=>x[0]===m[2]);
    return {texto:m[2], extra:(k?k[1]+' · ':'')+(m[1]==='hira'?'hiragana':'katakana')};
  }
  m = /^v(\d+)$/.exec(id);
  if(m){
    const v = VOCAB[Number(m[1])];
    return v ? {texto:v.term, extra:v.t+' · lição '+v.lesson} : {texto:id, extra:'vocabulário'};
  }
  m = /^p-(\d+)-(\d+)$/.exec(id);
  if(m){
    const p = PARTICLES[Number(m[1])], e = p && p.ex[Number(m[2])];
    return e ? {texto:e[0].replace('___', '［'+p.p+'］'), extra:'partícula '+p.p} : {texto:id, extra:'partícula'};
  }
  return {texto:id, extra:''};
}
function pctAcerto(t){
  const n = t.acertos + t.quase + t.erros;
  return n ? Math.round(t.acertos/n*100)+'%' : '—';
}
function quandoTreinou(iso){
  if(!iso) return 'nunca';
  const dias = Math.floor((Date.now()-new Date(iso).getTime())/86400000);
  return dias<=0 ? 'hoje' : dias===1 ? 'ontem' : `há ${dias} dias`;
}
function somaVocab(grupos){
  let d = 0, v = 0;
  Object.keys(grupos).forEach(k=>{ if(/^\d+$/.test(k)){ d += grupos[k].dominados; v += grupos[k].vistos; } });
  return {dominados:d, vistos:v};
}
function celulaLicao(g, total){
  if(!g) return '<td class="tcel">·</td>';
  const frac = total ? g.dominados/total : 0;
  const nivel = frac>=0.8 ? 4 : frac>=0.5 ? 3 : frac>=0.2 ? 2 : 1;
  return `<td class="tcel n${nivel}" title="${g.dominados} de ${total} dominadas · ${g.vistos} já vistas · ${g.erros} erro${g.erros===1?'':'s'}">${g.dominados}/${total}</td>`;
}
function licoesComTreino(alunos){
  const s = new Set();
  alunos.forEach(a=>Object.keys(a.treino.grupos).forEach(k=>{ if(/^\d+$/.test(k)) s.add(Number(k)); }));
  return [...s].sort((a,b)=>a-b);
}
function listaMaisErradas(itens, comAlunos){
  if(!itens.length) return '<div class="desc">Ninguém errou nada ainda. Quando errarem, aparece aqui.</div>';
  return `<div class="ptabelawrap"><table class="ptabela">
    <thead><tr><th>Item</th><th>Erros</th><th>Quase</th><th>Acertos</th>${comAlunos?'<th>Alunos</th>':'<th>Caixa</th>'}</tr></thead>
    <tbody>${itens.map(i=>{ const n = nomeItem(i.item); return `<tr>
      <td><span class="tjp">${h(n.texto)}</span> <span class="pmeta">${h(n.extra)}</span></td>
      <td><b>${i.erros}</b></td><td>${i.quase}</td><td>${i.acertos}</td>
      <td>${comAlunos ? i.alunos : i.caixa+'/5'}</td></tr>`; }).join('')}</tbody></table></div>`;
}

P.verTreinoTurma = function(id){ P.treinoTurma = id; P.ir('treino'); };
P.escolherTreinoTurma = function(id){ P.treinoTurma = id; carregar(); };

function profTreino(){
  totaisTreino();
  const {treinoTurmas:turmas, treino} = P.d;
  if(!turmas.length) return '<div class="panel"><div class="desc">Crie uma turma e coloque alunos nela para acompanhar o treino.</div></div>';
  const chips = turmas.length>1 ? `<div class="chiprow">${turmas.map(t=>chip(h(t.nome), P.treinoTurma===t.id, `P.escolherTreinoTurma(${t.id})`)).join('')}</div>` : '';
  if(!treino) return chips+'<div class="desc">Carregando…</div>';
  const alunos = treino.alunos;
  if(!alunos.length) return `${chips}<div class="panel"><h2>${h(treino.turma.nome)}</h2><div class="desc">A turma ainda não tem alunos.</div></div>`;
  const licoes = licoesComTreino(alunos);
  return `
  ${chips}
  <div class="panel">
    <h2>Treino · ${h(treino.turma.nome)}</h2>
    <div class="desc">O que cada aluno praticou na área Estudar, entrando com a própria conta. Toque no nome para ver os detalhes.</div>
    <div class="ptabelawrap"><table class="ptabela">
      <thead><tr><th>Aluno</th><th>Último treino</th><th>Dias (7 / 30)</th><th>Respostas 7 dias</th><th>Acerto</th><th>Vocabulário dominado</th><th>Kana</th><th>Partículas</th></tr></thead>
      <tbody>${alunos.map(a=>{ const t = a.treino, v = somaVocab(t.grupos), k = t.grupos.kana, p = t.grupos.particulas; return `<tr>
        <td><a href="#" onclick="P.abrir('treino-aluno', ${a.id});return false"><b>${h(a.nome)}</b></a></td>
        <td>${quandoTreinou(t.ultima_em)}</td>
        <td>${t.dias_7} / ${t.dias_30}</td>
        <td>${t.revisoes_7}</td>
        <td>${pctAcerto(t)}</td>
        <td>${v.dominados}<span class="pmeta"> de ${v.vistos} vistas</span></td>
        <td>${k?k.dominados:0}<span class="pmeta">/${TOTAL_KANA}</span></td>
        <td>${p?p.dominados:0}<span class="pmeta">/${TOTAL_PARTICULAS}</span></td></tr>`; }).join('')}</tbody></table></div>
    <div class="pmeta">Dominado = acertou várias vezes seguidas (caixa 4 ou 5 de 5). Acerto = respostas certas ÷ todas as respostas.</div>
  </div>

  <div class="panel">
    <h3>Vocabulário por lição</h3>
    ${licoes.length ? `<div class="ptabelawrap"><table class="ptabela tmapa">
      <thead><tr><th>Aluno</th>${licoes.map(l=>`<th>L${l}</th>`).join('')}</tr></thead>
      <tbody>${alunos.map(a=>`<tr><td>${h(a.nome)}</td>${licoes.map(l=>celulaLicao(a.treino.grupos[l], TOTAL_LICAO[l])).join('')}</tr>`).join('')}</tbody></table></div>
      <div class="pmeta">Palavras dominadas ÷ palavras da lição. Mais escuro = mais dominada. Passe o dedo ou o mouse para ver os erros.</div>`
    : '<div class="desc">Ninguém da turma treinou vocabulário ainda.</div>'}
  </div>

  <div class="panel">
    <h3>O que a turma mais erra</h3>
    ${listaMaisErradas(treino.mais_erradas, true)}
  </div>`;
}

function profTreinoAluno(){
  totaisTreino();
  const {aluno, treino:t, mais_erradas, dias} = P.d.treinoAluno;
  const porDia = {}; dias.forEach(d=>porDia[d.dia]=d);
  const tira = [];
  for(let i=29;i>=0;i--){
    const d = new Date(Date.now()-i*86400000);
    const k = d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
    const x = porDia[k], n = x ? x.revisoes : 0;
    const nivel = n===0 ? 0 : n<10 ? 1 : n<30 ? 2 : n<60 ? 3 : 4;
    tira.push(`<span class="tdia n${nivel}" title="${fmtData(k+'T12:00:00')}: ${n} resposta${n===1?'':'s'}${x?', '+x.acertos+' certas':''}"></span>`);
  }
  const licoes = Object.keys(t.grupos).filter(k=>/^\d+$/.test(k)).map(Number).sort((a,b)=>a-b);
  const linha = (nome, g, total)=>`<tr><td>${nome}</td><td>${g.dominados}<span class="pmeta">/${total}</span></td><td>${g.vistos}</td><td>${g.acertos}</td><td>${g.quase}</td><td><b>${g.erros}</b></td><td>${pctAcerto(g)}</td></tr>`;
  const v = somaVocab(t.grupos);
  return `
  <div class="rowbtns"><button class="smallbtn" onclick="P.voltar()">← Treino da turma</button></div>
  <div class="panel">
    <h2>${h(aluno.nome)}</h2>
    <div class="desc">${h(aluno.usuario)}${aluno.turmas.length?' · '+aluno.turmas.map(x=>h(x.nome)).join(', '):''}</div>
    <div class="statrow">
      <div class="stat"><b>${quandoTreinou(t.ultima_em)}</b>último treino</div>
      <div class="stat"><b>${t.dias_7} / ${t.dias_30}</b>dias treinando (7 / 30)</div>
      <div class="stat"><b>${t.revisoes}</b>respostas no total</div>
      <div class="stat"><b>${pctAcerto(t)}</b>de acerto</div>
      <div class="stat"><b>${v.dominados}</b>palavras dominadas</div>
    </div>
    <div class="pmeta">Últimos 30 dias</div>
    <div class="ttira">${tira.join('')}</div>
  </div>

  <div class="panel">
    <h3>Por lição</h3>
    ${t.revisoes ? `<div class="ptabelawrap"><table class="ptabela">
      <thead><tr><th></th><th>Dominadas</th><th>Vistas</th><th>Certo</th><th>Quase</th><th>Errado</th><th>Acerto</th></tr></thead>
      <tbody>${licoes.map(l=>linha('Lição '+l, t.grupos[l], TOTAL_LICAO[l]||0)).join('')}
      ${t.grupos.kana?linha('Kana', t.grupos.kana, TOTAL_KANA):''}
      ${t.grupos.particulas?linha('Partículas', t.grupos.particulas, TOTAL_PARTICULAS):''}</tbody></table></div>`
    : '<div class="desc">Ainda não treinou entrando com a conta.</div>'}
  </div>

  <div class="panel">
    <h3>Onde mais erra</h3>
    ${listaMaisErradas(mais_erradas, false)}
  </div>`;
}
