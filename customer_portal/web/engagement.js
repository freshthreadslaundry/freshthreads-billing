// Approved copy rotates between visits. Invoice facts and estimates never rotate.
const headlines = [
  ['Your weekends have a little more room.', 'For slow mornings, family time, or simply putting your feet up. Your time, your choice.'],
  ['Laundry handled. Time reclaimed.', 'A little less on your to-do list. A little more room for the things you love.'],
  ['Fresh clothes. More life.', 'We take care of the laundry, so you can get on with your kind of day.'],
  ['More time for whatever makes you happy.', 'Make plans. Take a breather. Leave a little room for doing nothing.']
];
export const MIN_TIME_SAVED_MINUTES = 3 * 60;
const earlyVisits = [
  ['A little more time for what matters.', 'You’ve begun taking laundry off your list. From everyday washing to ironing and shoe care, there are more ways we can help make your days feel lighter.'],
  ['Less on your list. More room for you.', 'You’ve already made a little breathing room. Let us help with more of the chores, so your next free moment feels truly yours.'],
  ['You’ve made space for better things.', 'A little help with laundry is just the beginning. Discover more ways to leave the chores with us—and the rush behind.']
];
const introductions = [
  ['Your free time deserves a fresh start.', 'Skip the sorting, washing and folding. Let us take laundry off your list and make room for your day.'],
  ['Make room for a slower Sunday.', 'From the laundry basket to the ironing board, there are chores you can happily hand over.'],
  ['A lighter to-do list looks good on you.', 'Let us handle the washing, folding and pressing. You decide what to do with the time back.']
];
const stories = {
  steamIron: [['Looking sharp. More time to spare.', 'Step out looking your best. We’ve handled the pressing.'], ['An ironing board on holiday.', 'Freshly pressed clothes, without giving up your evening.']],
  washFold: [['Your laundry’s done. Your time is yours.', 'Less sorting, washing and folding. More room for your kind of day.'], ['An empty basket. A little breathing room.', 'The everyday washing is one less thing to think about.']],
  washIron: [['Ready to wear. Ready for your day.', 'From laundry basket to wardrobe, we’ve taken care of the work.'], ['Good mornings start with less to do.', 'Washed, pressed and ready. Getting dressed is your only job.']],
  shoeCare: [['Fresh shoes. Plans to keep.', 'Skip the scrubbing and step into something fresh.'], ['Let your favourites step out again.', 'We handle the cleaning. You choose the next outing.']],
  dryCare: [['For the clothes that mean a little more.', 'Your favourite outfits, thoughtfully cared for—ready for the moments you’ll remember.'], ['Special outfits. Thoughtful care.', 'For the celebrations ahead and the favourites you reach for again.']],
  homeCare: [['Come home to a little more comfort.', 'Fresh sheets, cosy corners and that lovely feeling of a home refreshed.'], ['A fresh feeling, right at home.', 'Settle into the comfort of home. Leave the laundry to us.']]
};
const nudges = {
  steamIron: ['Let us take the ironing off your list, too.', 'Your washing has a helping hand. Your ironing board can take a break as well.', 'Explore steam ironing'],
  washFold: ['Imagine skipping the laundry basket, too.', 'You’ve handed over the pressing. Let us handle the washing and folding as well.', 'Explore wash & fold'],
  shoeCare: ['A fresh start for your favourite shoes?', 'Your clothes are taken care of. Let us handle the scrubbing for your shoes, too.', 'Explore shoe cleaning']
};
export function hoursText(minutes) {
  const hours = Math.round(minutes / 60 * 10) / 10;
  return hours < 0.1 ? 'Under 0.1 hours' : `~${hours.toLocaleString('en-IN', { maximumFractionDigits: 1 })} ${hours === 1 ? 'hour' : 'hours'}`;
}
export function buildEngagement(account, visit = 0) {
  const insight = account.timeSaved;
  const services = insight?.services || [];
  const completed = new Set([...(insight?.completedServices || []), ...services.filter(s => s.minutes > 0).map(s => s.key)]);
  const booked = new Set([...(insight?.bookedServices || []), ...completed]);
  const hasTime = Number.isFinite(insight?.totalMinutes) && insight.totalMinutes > 0;
  const showHours = hasTime && insight.totalMinutes >= MIN_TIME_SAVED_MINUTES;
  const hasBookings = account.invoices.some(i => !i.cancelled);
  const pool = showHours ? headlines : hasBookings ? earlyVisits : introductions;
  const [title, copy] = pool[visit % pool.length];
  const cards = [];
  for (const key of completed) {
    if (!stories[key]) continue;
    const [headline, text] = stories[key][visit % stories[key].length];
    const service = services.find(s => s.key === key);
    cards.push({ key, headline, text, hours: service?.minutes >= MIN_TIME_SAVED_MINUTES ? hoursText(service.minutes) : null });
  }
  let nudge = null;
  if (hasBookings) {
    const candidates = [];
    const usesWash = booked.has('washFold') || booked.has('washIron');
    if (usesWash && !booked.has('steamIron') && !booked.has('washIron')) candidates.push('steamIron');
    if (booked.has('steamIron') && !usesWash) candidates.push('washFold');
    if ((usesWash || booked.has('steamIron')) && !booked.has('shoeCare')) candidates.push('shoeCare');
    if (candidates.length) {
      const key = candidates[visit % candidates.length];
      const [headline, text, action] = nudges[key];
      nudge = { headline, text, action };
    }
  }
  return { title, copy, showHours, total: showHours ? hoursText(insight.totalMinutes) : hasBookings ? 'Make fresh a habit.' : 'Your time is yours',
    label: showHours ? 'of hands-on laundry work taken off your list' : hasBookings ? 'More of your day to enjoy. Less to carry in the back of your mind.' : 'Let us take care of the chores.',
    footnote: showHours ? 'Estimated time saved · All time' : hasBookings ? 'Fresh clothes. Fewer chores. More life.' : 'Discover washing, ironing and shoe care with a little help from FreshThreads.',
    cards, nudge };
}
export function nextVisit(storage, key) {
  try {
    const old = Number.parseInt(storage.getItem(key), 10);
    const next = Number.isFinite(old) && old >= 0 ? old + 1 : Math.floor(Math.random() * 12);
    storage.setItem(key, String(next)); return next;
  } catch { return Math.floor(Math.random() * 12); }
}
