const colectivo = document.querySelector('#id_colectivo');

function actualizarCampos() {
  const esProfesorado = colectivo.value === 'pdi';
  for (const campo of document.querySelectorAll('[data-profesorado]')) {
    campo.hidden = !esProfesorado;
    for (const control of campo.querySelectorAll('input, select')) {
      control.disabled = !esProfesorado;
    }
  }
}

colectivo.addEventListener('change', actualizarCampos);
actualizarCampos();
