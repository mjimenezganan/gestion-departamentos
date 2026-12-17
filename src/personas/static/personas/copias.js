{
  const todos = document.querySelector('[data-todos-cursos]');
  const cursos = Array.from(document.querySelectorAll('input[data-curso-backup]'));

  function copiarSeleccion() {
    for (const curso of cursos) curso.checked = todos.checked;
    todos.indeterminate = false;
  }

  function actualizarTodos() {
    todos.checked = false;
    todos.indeterminate = cursos.some((curso) => curso.checked);
  }

  if (todos && cursos.length) {
    todos.addEventListener('change', copiarSeleccion);
    for (const curso of cursos) curso.addEventListener('change', actualizarTodos);
    if (todos.checked) copiarSeleccion();
    else todos.indeterminate = cursos.some((curso) => curso.checked);
  }
}

const filtrosCopias = document.querySelector('[data-filtros-copias]');
if (filtrosCopias) filtrosCopias.addEventListener('change', () => filtrosCopias.requestSubmit());

const seleccionCopias = document.querySelector('[data-seleccion-copias]');
const marcarCopias = seleccionCopias && seleccionCopias.querySelector('[data-marcar-copias]');
if (marcarCopias) {
  const casillas = Array.from(seleccionCopias.querySelectorAll('input[name="copias"]'));
  const borrar = seleccionCopias.querySelector('button[type="submit"]');

  function actualizarSeleccion() {
    const seleccionadas = casillas.filter((casilla) => casilla.checked).length;
    marcarCopias.checked = seleccionadas === casillas.length;
    marcarCopias.indeterminate = seleccionadas > 0 && seleccionadas < casillas.length;
    borrar.disabled = seleccionadas === 0;
  }

  marcarCopias.closest('[data-seleccion-visible]').hidden = false;
  marcarCopias.addEventListener('change', () => {
    for (const casilla of casillas) casilla.checked = marcarCopias.checked;
    actualizarSeleccion();
  });
  seleccionCopias.addEventListener('change', actualizarSeleccion);
  seleccionCopias.addEventListener('formdata', ({ formData }) => {
    formData.set('copias', formData.getAll('copias').join('\n'));
  });
  actualizarSeleccion();
}
