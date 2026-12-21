const listadoClases = document.getElementById('clases-del-curso');
const filtrosAulas = document.getElementById('filtros-aulas');

function actualizarHorario(horario) {
  const inicio = horario.querySelector('[data-inicio-clases]');
  const semana = horario.querySelector('[data-semana-fusion]');
  horario.querySelector('[data-control-semana]').hidden = inicio.checked;
  semana.disabled = inicio.checked;
}

function actualizarSeleccionClases(formulario, inicial) {
  const desdeInicio = formulario.querySelector('[data-nueva-agrupacion] [data-inicio-clases]')?.checked ?? true;
  const seleccion = inicial?.closest('[data-fila-clase]')
    || formulario.querySelector('[name="clases"]:checked')?.closest('[data-fila-clase]');
  const filtrarCoordinacion = seleccion && formulario.hasAttribute('data-coordinacion');
  if (filtrosAulas) filtrosAulas.hidden = Boolean(filtrarCoordinacion);
  formulario.querySelector('[data-seleccion-activa]').hidden = !seleccion;

  function periodo(fila) {
    const codigo = fila.dataset.periodo;
    return !desdeInicio && (codigo === 'A' || codigo === 'I') ? 'A-I' : codigo;
  }

  for (const fila of formulario.querySelectorAll('[data-fila-clase]')) {
    fila.hidden = filtrarCoordinacion
      ? fila.dataset.coordinador !== seleccion.dataset.coordinador
      : fila.hasAttribute('data-oculta-por-filtros');
    const incompatible = Boolean(seleccion && periodo(fila) !== periodo(seleccion));
    fila.classList.toggle('periodo-incompatible', incompatible);
    const control = fila.querySelector('[name="clases"]');
    if (control) {
      control.disabled = fila.hidden || incompatible;
      if (control.disabled) control.checked = false;
    }
  }
}

listadoClases.addEventListener('change', evento => {
  const control = evento.target;
  const formulario = control.closest('[data-seleccion-clases]');
  if (!formulario) return;
  if (control.matches('[data-inicio-clases]')) {
    actualizarHorario(control.closest('[data-horario-agrupacion]'));
    if (control.closest('[data-nueva-agrupacion]')) actualizarSeleccionClases(formulario);
  } else if (control.matches('[name="clases"]')) {
    actualizarSeleccionClases(formulario, control.checked ? control : null);
  }
});

listadoClases.addEventListener('click', evento => {
  const objetivo = evento.target;
  const editar = objetivo.closest('[data-editar-fusion]')
    || (!objetivo.closest('a, button, input, label, select, textarea')
        && objetivo.closest('[data-cabecera-agrupacion]')?.querySelector('[data-editar-fusion]'));
  if (editar) {
    const panel = document.getElementById(editar.getAttribute('aria-controls'));
    panel.hidden = !panel.hidden;
    editar.setAttribute('aria-expanded', String(!panel.hidden));
    if (!panel.hidden) panel.querySelector('[data-inicio-clases]').focus();
  }
  const limpiar = evento.target.closest('[data-limpiar-seleccion]');
  if (!limpiar) return;
  const formulario = limpiar.closest('[data-seleccion-clases]');
  for (const control of formulario.querySelectorAll('[name="clases"]:checked')) control.checked = false;
  actualizarSeleccionClases(formulario);
  formulario.querySelector('[data-fila-clase]:not([hidden]) [name="clases"]:not(:disabled)')?.focus();
});

function restaurarSeleccionClases() {
  const formulario = listadoClases.querySelector('[data-seleccion-clases]');
  if (!formulario) return;
  for (const horario of formulario.querySelectorAll('[data-horario-agrupacion]')) actualizarHorario(horario);
  actualizarSeleccionClases(formulario);
}

new MutationObserver(restaurarSeleccionClases).observe(listadoClases, { childList: true });
window.addEventListener('pageshow', restaurarSeleccionClases);
restaurarSeleccionClases();

listadoClases.addEventListener('input', evento => {
  const control = evento.target;
  if (!control.matches('[data-semana-fusion]')) return;
  control.closest('[data-horario-agrupacion]').querySelector('[data-valor-semana]').value = control.value;
});

listadoClases.addEventListener('keydown', evento => {
  const campo = evento.target;
  if (evento.key !== 'Enter' || evento.isComposing || !campo.matches('.acciones-aula input')) return;
  const guardar = campo.closest('.acciones-aula').querySelector('[name="guardar_aula"], [name="guardar_aula_comun"]');
  if (!guardar) return;
  evento.preventDefault();
  campo.form.requestSubmit(guardar);
});

// En listados largos, enviar solo los campos de ubicación de la fila que se guarda.
listadoClases.addEventListener('formdata', evento => {
  const datos = evento.formData;
  const comun = datos.get('guardar_aula_comun');
  const clave = comun ? 'comun-' + comun : datos.get('guardar_aula');
  for (const nombre of Array.from(datos.keys())) {
    if (/^(aula|centro)-/.test(nombre) && nombre !== 'aula-' + clave && nombre !== 'centro-' + clave) {
      datos.delete(nombre);
    }
  }
});
