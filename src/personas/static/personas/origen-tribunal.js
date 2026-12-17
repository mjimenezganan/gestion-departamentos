{
  const formulario = document.querySelector('[data-copia-tribunal]');
  if (formulario) {
    const titulacion = formulario.querySelector('[data-titulacion-origen]');
    const asignatura = formulario.querySelector('[data-asignatura-origen]');
    const copiar = formulario.querySelector('button[type="submit"]');
    const opciones = Array.from(asignatura.options);

    function habilitarCopia() {
      copiar.disabled = !asignatura.value;
    }

    function filtrarAsignaturas() {
      const elegida = asignatura.value;
      const visibles = opciones.filter(opcion => !opcion.value || opcion.dataset.titulacion === titulacion.value);
      asignatura.replaceChildren(...visibles);
      asignatura.value = visibles.some(opcion => opcion.value === elegida) ? elegida : '';
      asignatura.disabled = !titulacion.value;
      habilitarCopia();
    }

    titulacion.addEventListener('change', filtrarAsignaturas);
    asignatura.addEventListener('change', habilitarCopia);
    filtrarAsignaturas();
  }
}
