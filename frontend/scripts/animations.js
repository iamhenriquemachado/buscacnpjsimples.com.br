// Endereço da API: local durante o desenvolvimento, produção nos demais casos.
const LOCAL_HOSTS = ['localhost', '127.0.0.1', ''];
const API_BASE_URL = LOCAL_HOSTS.includes(window.location.hostname)
  ? 'http://localhost:8000'
  : 'https://api-buscacnpjsimples.com.br';
const REQUEST_TIMEOUT_MS = 15000;

const EXAMPLE = {
  cnpj: '00000000000000',
  razao_social: 'EMPRESA EXEMPLO LTDA',
  nome_fantasia: 'EXEMPLO',
  matriz_filial: 'Matriz',
  situacao_cadastral: 'Ativa',
  data_inicio_atividade: '2000-01-01',
  cnae_principal: '4711302 - Comércio varejista de mercadorias em geral',
  natureza_juridica: '2062 - Sociedade Empresária Limitada',
  capital_social: '1000,00',
  porte_empresa: 'Microempresa (ME)',
  municipio: 'SAO PAULO',
  uf: 'SP',
  telefones: [{ ddd: '11', numero: '900000000', is_fax: false }],
  opcao_simples: true,
  opcao_mei: false,
  QSA: [{ nome_socio: 'SOCIA EXEMPLO', qualificacao_socio: 'Administrador' }],
};

const $ = (id) => document.getElementById(id);
const input = $('cnpjInput');
const resultBody = $('resultBody');
let currentRequest = null;

// Cria elementos sem innerHTML: os dados da API entram sempre como texto.
function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children);
  return node;
}

// ---------- CNPJ ----------

function normalizeCnpj(value) {
  return value.replace(/[.\-/\s]/g, '').toUpperCase();
}

// Aceita CNPJ numérico e alfanumérico (módulo 11, valor ASCII menos 48).
function isValidCnpj(cnpj) {
  if (!/^[0-9A-Z]{12}[0-9]{2}$/.test(cnpj)) return false;
  const weights = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2];
  return [12, 13].every((length) => {
    const used = weights.slice(-length);
    const sum = used.reduce((acc, w, i) => acc + (cnpj.charCodeAt(i) - 48) * w, 0);
    const rest = sum % 11;
    return Number(cnpj[length]) === (rest < 2 ? 0 : 11 - rest);
  });
}

// ---------- Formatação ----------

function formatCnpj(cnpj) {
  return cnpj.replace(/^(.{2})(.{3})(.{3})(.{4})(.{2})$/, '$1.$2.$3/$4-$5');
}

function formatDate(value) {
  return value ? value.split('-').reverse().join('/') : null;
}

function formatMoney(value) {
  const number = Number(value?.replace(',', '.'));
  if (!value || Number.isNaN(number)) return value;
  return number.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
}

function formatPhones(phones) {
  return phones
    .map((p) => `${p.ddd ? `(${p.ddd}) ` : ''}${p.numero}${p.is_fax ? ' (fax)' : ''}`)
    .join(', ');
}

function formatOption(value) {
  return value === null ? null : value ? 'Sim' : 'Não';
}

// ---------- Resultado ----------

function renderJson(data) {
  const text = JSON.stringify(data, null, 2);
  const token = /("(?:\\.|[^"\\])*")(\s*:)?|\b(?:true|false|null)\b|-?\d+/g;
  const nodes = [];
  let last = 0;
  for (const match of text.matchAll(token)) {
    const [whole, string, colon] = match;
    const kind = colon ? 'j-key' : string ? 'j-string' : 'j-literal';
    nodes.push(text.slice(last, match.index), el('span', kind, string || whole), colon || '');
    last = match.index + whole.length;
  }
  $('panelJson').replaceChildren(...nodes, text.slice(last));
}

function renderSummary(data) {
  const address = [data.logradouro, data.numero, data.complemento, data.bairro];
  const facts = [
    ['CNPJ', formatCnpj(data.cnpj)],
    ['Nome fantasia', data.nome_fantasia],
    ['Abertura', formatDate(data.data_inicio_atividade)],
    ['Porte', data.porte_empresa],
    ['Capital social', formatMoney(data.capital_social)],
    ['Natureza jurídica', data.natureza_juridica],
    ['Atividade principal', data.cnae_principal],
    ['Endereço', address.filter(Boolean).join(', ')],
    ['Município', [data.municipio, data.uf].filter(Boolean).join(' - ')],
    ['Telefones', formatPhones(data.telefones)],
    ['E-mail', data.email],
    ['Simples Nacional', formatOption(data.opcao_simples)],
    ['MEI', formatOption(data.opcao_mei)],
    ['Sócios', data.QSA.map((s) => s.nome_socio).filter(Boolean).join(', ')],
  ].filter(([, value]) => value);

  const active = data.situacao_cadastral === 'Ativa';
  $('panelSummary').replaceChildren(
    el('h3', '', data.razao_social || 'Razão social não informada'),
    el('p', `state${active ? ' active' : ''}`, data.situacao_cadastral || 'Situação não informada'),
    el('dl', 'facts', ...facts.map(([k, v]) => el('div', '', el('dt', '', k), el('dd', '', v))))
  );
}

function renderResult(data) {
  renderJson(data);
  if (data.cnpj) {
    renderSummary(data);
  } else {
    $('panelSummary').replaceChildren(el('p', '', data.mensagem));
  }
  resultBody.scrollTop = 0;
}

function setStatus(text, isError = false) {
  $('searchStatus').textContent = text;
  $('searchStatus').classList.toggle('error', isError);
}

// ---------- Consulta ----------

async function search(value) {
  const cnpj = normalizeCnpj(value);
  const valid = isValidCnpj(cnpj);
  input.parentElement.classList.toggle('invalid', !valid);
  input.setAttribute('aria-invalid', String(!valid));
  if (!valid) {
    setStatus('CNPJ inválido. Confira os 14 caracteres.', true);
    input.focus();
    return;
  }

  input.value = formatCnpj(cnpj);
  currentRequest?.abort('replaced');
  const request = new AbortController();
  currentRequest = request;
  const timeout = setTimeout(() => request.abort('timeout'), REQUEST_TIMEOUT_MS);
  setStatus('Consultando...');
  resultBody.classList.add('loading');
  const start = performance.now();
  try {
    const response = await fetch(`${API_BASE_URL}/cnpj/${cnpj}`, { signal: request.signal });
    const data = await response.json();
    const elapsed = Math.round(performance.now() - start);
    renderResult(data);
    if (response.ok) {
      setStatus(`200 em ${elapsed} ms`);
    } else {
      setStatus(`${response.status}: ${data.mensagem}`, true);
    }
  } catch (err) {
    if (request.signal.reason === 'replaced') return;
    console.error('Erro na consulta:', err);
    setStatus('Não foi possível conectar à API. Tente novamente.', true);
  } finally {
    clearTimeout(timeout);
    if (currentRequest === request) resultBody.classList.remove('loading');
  }
}

async function loadStatus() {
  try {
    const response = await fetch(`${API_BASE_URL}/status`);
    if (!response.ok) return;
    const status = await response.json();
    $('totalCnpjs').textContent = status.total_cnpjs.toLocaleString('pt-BR');
    $('lastUpdate').textContent = formatDate(status.data_extracao);
    $('dataset').hidden = false;
  } catch (err) {
    console.error('Não foi possível carregar os dados da base:', err);
  }
}

// ---------- Componentes ----------

function setupTabs(tablist) {
  const tabs = [...tablist.querySelectorAll('[role="tab"]')];
  const select = (selected) => {
    tabs.forEach((tab) => {
      const active = tab === selected;
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
      $(tab.getAttribute('aria-controls')).hidden = !active;
    });
  };
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => select(tab));
    tab.addEventListener('keydown', (event) => {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!step) return;
      const next = tabs[(index + step + tabs.length) % tabs.length];
      select(next);
      next.focus();
    });
  });
}

function setupCopy(button, getText) {
  let timer;
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(getText());
      button.textContent = 'Copiado';
    } catch (err) {
      console.error('Erro ao copiar:', err);
      button.textContent = 'Não copiou';
    }
    clearTimeout(timer);
    timer = setTimeout(() => (button.textContent = 'Copiar'), 2000);
  });
}

// Destaca no menu lateral a seção que está sendo lida.
function setupDocsNav() {
  const links = [...document.querySelectorAll('.docs-nav a')];
  const sections = links.map((link) => document.querySelector(link.hash));
  const update = () => {
    const atEnd = window.innerHeight + window.scrollY >= document.body.scrollHeight - 2;
    const passed = sections.filter((s) => s.getBoundingClientRect().top < 160).length;
    const current = atEnd ? links.length - 1 : Math.max(passed - 1, 0);
    links.forEach((link, i) => {
      if (i === current) link.setAttribute('aria-current', 'true');
      else link.removeAttribute('aria-current');
    });
  };
  window.addEventListener('scroll', update, { passive: true });
  update();
}

// ---------- Inicialização ----------

$('year').textContent = new Date().getFullYear();
document.querySelectorAll('[role="tablist"]').forEach(setupTabs);
setupCopy($('copyResult'), () => $('panelJson').textContent);
setupCopy($('copyCode'), () => document.querySelector('.code pre:not([hidden])').textContent);
setupDocsNav();

$('searchForm').addEventListener('submit', (event) => {
  event.preventDefault();
  search(input.value);
});
input.addEventListener('input', () => {
  input.parentElement.classList.remove('invalid');
  input.removeAttribute('aria-invalid');
});
document.querySelectorAll('[data-cnpj]').forEach((button) => {
  button.addEventListener('click', () => search(button.dataset.cnpj));
});

renderResult(EXAMPLE);
loadStatus();
