import {ReportFiles} from './report-files.mjs';

function isTestingBots(destination) {
  return destination?.title?.trim().toLowerCase().replace(/\s+/g,'') === 'testingbots';
}

export function reportDestinations(kind, primary, groups, {forecast=false}={}) {
  function unique(destinations, matches) {
    const distinct = new Map();
    for (const destination of destinations) {
      if (/^-\d+$/.test(destination?.chatId) && matches(destination)) {
        distinct.set(String(destination.chatId),destination);
      }
    }
    return distinct.size === 1 ? [...distinct.values()] : [];
  }
  const testing = unique([...groups,primary],isTestingBots);
  if (kind === 'short' || kind === 'full') return testing;
  if (kind !== 'png' && kind !== 'summary') return [];
  if (forecast) return testing;
  const treasury = unique(groups,d => d.mode==='full' && d.title?.trim().toLowerCase()==='казначейство убрир');
  return [...treasury,...testing];
}
export async function deliverWeeklyReport(store, job, key, kind, file, destinations, send) {
  if (!destinations.length) return {status:'skipped'};
  const statuses = [];
  for (const destination of destinations) {
    const reports = new ReportFiles(store,payload=>send(destination,payload));
    const result = await reports.deliver(job,key,kind,file,destination);
    statuses.push(result.status);
  }
  if (statuses.includes('needs_file')) return {status:'needs_file'};
  return {status:statuses.every(status=>status==='completed')?'completed':'delivery_uncertain'};
}
