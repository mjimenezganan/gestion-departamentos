const formulario = document.querySelector('#confirmar-enlace');
const token = new URLSearchParams(location.hash.slice(1)).get('token');
history.replaceState(null, '', location.pathname);

if (token && /^[A-Za-z0-9_-]{43}$/.test(token)) {
  formulario.elements.token.value = token;
  formulario.querySelector('button').disabled = false;
} else {
  document.querySelector('#estado-enlace').textContent = 'Abre el enlace que recibiste por correo o solicita uno nuevo.';
}
