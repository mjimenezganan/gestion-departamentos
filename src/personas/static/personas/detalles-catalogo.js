{
  const detalle = document.createElement('div');
  detalle.className = 'detalle-catalogo';
  detalle.id = 'descripcion-flotante';
  detalle.setAttribute('role', 'tooltip');
  detalle.hidden = true;
  document.body.append(detalle);
  let activador = null;

  function ocultar() {
    if (activador) activador.removeAttribute('aria-describedby');
    detalle.hidden = true;
    activador = null;
  }

  function mostrar(control) {
    if (!control || control === activador) return;
    ocultar();
    activador = control;
    const titulo = control.getAttribute('title');
    if (titulo) {
      control.dataset.detalleControl = titulo;
      control.removeAttribute('title');
    }
    control.setAttribute('aria-describedby', detalle.id);
    detalle.textContent = control.dataset.detalleCatalogo || control.dataset.detalleFase || control.dataset.detalleFila || control.dataset.detalleControl;
    detalle.hidden = false;
    const margen = 8;
    const posicion = control.getBoundingClientRect();
    const ancho = document.documentElement.clientWidth;
    detalle.style.left = `${Math.max(margen, Math.min(posicion.left, ancho - detalle.offsetWidth - margen))}px`;
    const encima = posicion.top - detalle.offsetHeight - margen;
    const debajo = posicion.bottom + margen;
    const cabeDebajo = debajo + detalle.offsetHeight + margen <= document.documentElement.clientHeight;
    detalle.style.top = `${Math.max(margen, cabeDebajo ? debajo : encima)}px`;
  }

  const selector = '[data-detalle-catalogo], [data-detalle-fase], [data-detalle-fila], .boton-icono[title], [data-detalle-control]';
  for (const evento of ['pointerover', 'focusin']) {
    document.addEventListener(evento, accion => mostrar(accion.target.closest(selector)));
  }
  document.addEventListener('pointerout', evento => {
    if (activador && activador.contains(evento.target) && !activador.contains(evento.relatedTarget)
        && document.activeElement !== activador) ocultar();
  });
  document.addEventListener('focusout', evento => {
    if (activador && activador.contains(evento.target) && !activador.contains(evento.relatedTarget)) ocultar();
  });
  document.addEventListener('click', evento => {
    const control = evento.target.closest('[data-detalle-catalogo]');
    if (control) mostrar(control);
    else if (!evento.target.closest(selector)) ocultar();
  });
  document.addEventListener('keydown', evento => {
    if (evento.key === 'Escape') ocultar();
  });
  window.addEventListener('resize', ocultar);
  window.addEventListener('scroll', ocultar, true);
}
