import {reportDestinations} from './report-routing.mjs';

export async function reportAlert(store, id, targets, payload, notify) {
  const {mode, end, issues} = payload;
  if (!['actual', 'forecast'].includes(mode) || !/^\d{4}-\d{2}-\d{2}$/.test(end) || !Array.isArray(issues) || !issues.length) {
    throw Error('Invalid report diagnostic');
  }
  const key = `report-quality:${mode}:${id}`;
  const previous = await store.get(key);
  if (previous?.status === 'sent' || previous?.status === 'sending') return previous;
  const clean = (value, limit) => String(value ?? '').replace(/https?:\/\/\S+|\S+@\S+|[\w-]{30,}/g, '[скрыто]')
    .replace(/[\x00-\x1f\x7f]/g, ' ').slice(0, limit);
  const lines = [...new Set(issues.slice(0, 100).map(issue =>
    `• ${clean(issue.file, 45)} / ${clean(issue.block, 75)} / ${clean(issue.stage, 35)}: ${clean(issue.reason, 160)}`))];
  const label = mode === 'forecast' ? 'Предрелизный прогноз' : 'Фактический выпуск';
  const header = `${label} недельной инфляции · неделя по ${end}\nИсключено после повторной попытки:\n`;
  const destinations = reportDestinations('full',null,targets);
  if (destinations.length !== 1) {
    const record = {status:'unconfigured',end,lines};
    await store.put(key,record);
    return record;
  }
  await store.put(key,{status:'sending',end,lines});
  let message = header;
  for (const [index,line] of lines.entries()) {
    if (message.length + line.length > 3750) {
      message += `\nОстальные записи в журнале диагностики: ${lines.length - index}.`;
      break;
    }
    message += line + '\n';
  }
  await notify(destinations[0],message.trim());
  const record = {status:'sent',end,lines};
  await store.put(key,record);
  return record;
}
