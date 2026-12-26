// خلفية واحدة مشتركة للقسمين: تبديل متزامن مع Parallax
(() => {
  const stage = document.querySelector('.stage2');
  const box = stage.querySelector('.backdrop');
  const imgs = [...box.querySelectorAll('img')];
  const slides = JSON.parse(stage.dataset.slides);
  let index = 0, active = 0, busy = false;
  async function next() {
    if (busy || document.hidden || slides.length < 2) return;
    busy = true;
    const i = (index + 1) % slides.length, img = imgs[1 - active];
    img.src = slides[i];
    try {
      await img.decode();  // لا تبديل قبل اكتمال التحميل، فلا وميض ولا فراغ
      img.classList.add('on');
      imgs[active].classList.remove('on');
      active = 1 - active;
    } catch (e) { /* صورة تالفة: تبقى الحالية */ }
    index = i;
    busy = false;
  }
  setInterval(next, Math.max(3, Number(stage.dataset.seconds)) * 1000);
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
    addEventListener('scroll', () => requestAnimationFrame(() => {
      box.style.setProperty('--shift', (scrollY * .12).toFixed(1) + 'px');
    }), { passive: true });
  }
})();
