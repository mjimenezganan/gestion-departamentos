const selectorCurso = document.querySelector('[data-selector-curso]');
if (selectorCurso) {
  selectorCurso.elements.curso.addEventListener('change', () => selectorCurso.requestSubmit());
}

const modoProfesor = document.querySelector('[data-modo-profesor]');
if (modoProfesor) {
  modoProfesor.elements.activar.addEventListener('change', () => modoProfesor.requestSubmit());
}

const nombreCurso = document.querySelector('[data-nombre-curso]');
if (nombreCurso) {
  const inicioCurso = document.querySelector('#id_inicio');
  function mostrarNombreCurso() {
    const inicio = inicioCurso.valueAsNumber;
    const valido = inicioCurso.validity.valid && Number.isInteger(inicio);
    nombreCurso.textContent = valido ? `Curso: ${inicio}/${inicio + 1}` : 'Curso: —';
  }
  inicioCurso.addEventListener('input', mostrarNombreCurso);
  mostrarNombreCurso();
}
const menus = document.querySelectorAll('.cuenta .menu-grupo');
if (menus.length) {
  function cerrarMenus(excepto = null) {
    for (const menu of menus) {
      if (menu !== excepto) menu.open = false;
    }
  }

  document.addEventListener('click', (evento) => {
    const resumen = evento.target.closest('.menu-grupo > summary');
    cerrarMenus(resumen ? resumen.parentElement : null);
  });
  document.addEventListener('keydown', (evento) => {
    if (evento.key !== 'Escape') return;
    const abierto = Array.from(menus).find(menu => menu.open);
    if (abierto) {
      cerrarMenus();
      abierto.querySelector('summary').focus();
    }
  });
  window.addEventListener('pageshow', () => cerrarMenus());
}

const abrirMenu = document.querySelector('.abrir-menu');
if (abrirMenu) {
  const movil = window.matchMedia('(max-width: 800px)');
  const plegar = () => abrirMenu.setAttribute('aria-expanded', 'false');
  function ajustarMenu() {
    abrirMenu.hidden = !movil.matches;
    plegar();
  }
  ajustarMenu();
  movil.addEventListener('change', ajustarMenu);
  abrirMenu.addEventListener('click', () => {
    abrirMenu.setAttribute('aria-expanded', String(abrirMenu.getAttribute('aria-expanded') !== 'true'));
  });
  document.addEventListener('click', evento => {
    if (!evento.target.closest('.cuenta')) plegar();
  });
  document.addEventListener('keydown', evento => {
    if (evento.key === 'Escape' && abrirMenu.getAttribute('aria-expanded') === 'true') {
      plegar();
      abrirMenu.focus();
    }
  });
  window.addEventListener('pageshow', plegar);
}
