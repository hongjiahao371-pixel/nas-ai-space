// Mount the controls for one review canvas and stop animation on disposal.
export function bindPreviewControls(canvas, apply, rotate) {
  const controls = canvas.parentElement?.querySelector('.model-preview-controls');
  if (!controls) return () => {};
  const rotateButton = controls.querySelector('[data-model-rotate]');
  const wire = controls.querySelector('[data-model-wire]');
  const light = controls.querySelector('[data-model-light]');
  const controller = new AbortController();
  const signal = controller.signal;
  let animation = 0;
  let last = 0;

  function tick(now) {
    if (last) rotate(Math.min(now - last, 50) * .0005);
    last = now;
    animation = requestAnimationFrame(tick);
  }

  rotateButton.addEventListener('click', () => {
    const enabled = rotateButton.getAttribute('aria-pressed') !== 'true';
    rotateButton.setAttribute('aria-pressed', String(enabled));
    if (enabled) {
      last = 0;
      animation = requestAnimationFrame(tick);
    } else {
      cancelAnimationFrame(animation);
    }
  }, {signal});

  const applyControls = () => apply(wire.checked, Number(light.value));
  wire.addEventListener('change', applyControls, {signal});
  light.addEventListener('input', applyControls, {signal});
  controls.hidden = false;
  return () => {
    controller.abort();
    cancelAnimationFrame(animation);
    controls.hidden = true;
  };
}

// Mouse drags rotate or pan. Two touch contacts move and scale the same
// view. Keep each contact's last position so lifting a finger cannot jump.
export function bindModelGestures(canvas, orbit, panZoom) {
  const controller = new AbortController();
  const {signal} = controller;
  const contacts = new Map();

  function pair() {
    const [a, b] = contacts.values();
    return {x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, distance: Math.hypot(a.x - b.x, a.y - b.y)};
  }
  canvas.addEventListener('pointerdown', event => {
    if (event.button !== 0 && event.button !== 2) return;
    if (contacts.size && (contacts.size >= 2 || event.pointerType !== 'touch' ||
        contacts.values().next().value.type !== 'touch')) return;
    contacts.set(event.pointerId, {x: event.clientX, y: event.clientY, type: event.pointerType,
      pan: event.button === 2 || event.shiftKey});
    canvas.setPointerCapture(event.pointerId);
  }, {signal});
  canvas.addEventListener('pointermove', event => {
    const contact = contacts.get(event.pointerId);
    if (!contact) return;
    const before = contacts.size === 2 ? pair() : null;
    const dx = event.clientX - contact.x, dy = event.clientY - contact.y;
    contact.x = event.clientX;
    contact.y = event.clientY;
    if (before) {
      const after = pair();
      const zoom = before.distance > 1 && after.distance > 1 ? after.distance / before.distance : 1;
      const rect = canvas.getBoundingClientRect();
      const anchor = {x: before.x - rect.left - rect.width / 2, y: before.y - rect.top - rect.height / 2};
      panZoom(after.x - before.x, after.y - before.y, zoom, anchor);
    } else if (contact.pan) {
      panZoom(dx, dy, 1, {x: 0, y: 0});
    } else {
      orbit(dx, dy);
    }
  }, {signal});
  const end = event => contacts.delete(event.pointerId);
  for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) canvas.addEventListener(name, end, {signal});
  canvas.addEventListener('contextmenu', event => event.preventDefault(), {signal});
  return {
    get active() { return contacts.size > 0; },
    dispose() { controller.abort(); contacts.clear(); },
  };
}
