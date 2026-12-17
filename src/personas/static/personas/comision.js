const comision = document.querySelector('[data-comision]');
if (comision) {
  const guardar = comision.querySelector('button[type="submit"]');
  const selectores = [...comision.querySelectorAll('select')];
  const iniciales = selectores.map(selector => selector.value);
  const actualizar = () => {
    guardar.disabled = selectores.every((selector, i) => selector.value === iniciales[i]);
  };
  comision.addEventListener('change', actualizar);
  if (!comision.querySelector('.errorlist')) actualizar();
}
