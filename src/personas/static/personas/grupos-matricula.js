const gruposMatricula = document.querySelector('[data-grupos]');

if (gruposMatricula) {
  const filas = gruposMatricula.querySelector('[data-filas-grupos]');
  const plantilla = gruposMatricula.querySelector('[data-grupo-plantilla]');
  const total = gruposMatricula.querySelector('[name="grupos-TOTAL_FORMS"]');
  const anadir = gruposMatricula.querySelector('[data-anadir-grupo]');

  function quitar(fila) {
    fila.querySelector('[name$="-DELETE"]').checked = true;
    fila.hidden = true;
    for (const control of fila.querySelectorAll('input:not([name$="-DELETE"]), select')) {
      control.disabled = true;
    }
  }

  anadir.addEventListener('click', () => {
    const indice = Number(total.value);
    filas.insertAdjacentHTML('beforeend', plantilla.innerHTML.replace(/__prefix__/g, indice));
    total.value = indice + 1;
    filas.lastElementChild.querySelector('select').focus();
  });
  filas.addEventListener('click', evento => {
    const boton = evento.target.closest('[data-quitar-grupo]');
    if (boton) {
      quitar(boton.closest('tr'));
      anadir.focus();
    }
  });
  for (const borrado of filas.querySelectorAll('[name$="-DELETE"]:checked')) {
    quitar(borrado.closest('tr'));
  }
}
