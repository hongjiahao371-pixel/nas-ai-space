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
