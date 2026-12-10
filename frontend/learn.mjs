// /frontend/learn.mjs
// Use native modal dialogs for focus trapping, Escape and focus restoration.
export function initializeLearning(doc) {
    const openTopic = hash => {
        const topic = doc.getElementById(hash.slice(1));
        if (!topic || !topic.classList.contains('lesson-detail')) return;
        doc.querySelector('.lesson-detail[open]')?.close();
        topic.showModal();
        topic.scrollTop = 0;
    };
    doc.addEventListener('click', event => {
        const current = doc.querySelector('.lesson-detail[open]');
        if (current && (event.target === current || event.target.closest('.lesson-close'))) {
            current.close();
            return;
        }
        const link = event.target.closest('a');
        if (!link) return;
        const href = link.getAttribute('href');
        if (href.startsWith('#topic-')) {
            event.preventDefault();
            openTopic(href);
        } else if (current && href === '/learn#learn') {
            event.preventDefault();
            current.close();
        }
    });
    // Preserve direct topic bookmarks without leaving a stale hash on dismissal.
    if (doc.location.hash.startsWith('#topic-')) {
        openTopic(doc.location.hash);
        doc.defaultView.history.replaceState(null, '', doc.location.pathname + doc.location.search);
    }
}
initializeLearning(document);
