(() => {
    'use strict';
    // Apply the saved light appearance before first paint.
    try {
        if (localStorage.getItem('landppt-theme') === 'light') document.documentElement.dataset.theme = 'light';
    } catch (error) { /* Storage may be unavailable; keep the default. */ }
})();
