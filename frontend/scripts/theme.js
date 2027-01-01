// Carregado antes do CSS para a página não piscar no tema errado.
const systemDark = window.matchMedia('(prefers-color-scheme: dark)');

function savedTheme() {
  try {
    const theme = localStorage.getItem('theme');
    return ['light', 'dark'].includes(theme) ? theme : null;
  } catch {
    return null; // Armazenamento bloqueado pelo navegador.
  }
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  document
    .querySelector('meta[name="theme-color"]')
    .setAttribute('content', theme === 'dark' ? '#0c1210' : '#ffffff');
  document.getElementById('themeToggle')?.setAttribute('aria-pressed', String(theme === 'dark'));
}

applyTheme(savedTheme() ?? (systemDark.matches ? 'dark' : 'light'));

// Sem escolha salva, acompanha a mudança do sistema.
systemDark.addEventListener('change', () => {
  if (!savedTheme()) applyTheme(systemDark.matches ? 'dark' : 'light');
});

document.addEventListener('DOMContentLoaded', () => {
  applyTheme(document.documentElement.dataset.theme);
  document.getElementById('themeToggle').addEventListener('click', () => {
    const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    applyTheme(theme);
    try {
      localStorage.setItem('theme', theme);
    } catch {
      // A escolha vale só para esta visita.
    }
  });
});
