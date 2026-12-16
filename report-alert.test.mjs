import test from 'node:test';
import assert from 'node:assert/strict';
import {reportAlert} from './report-alert.mjs';

function storage() {
  const saved = new Map();
  saved.put = (key,value) => saved.set(key,value);
  return saved;
}

test('only Testing Bots gets one diagnostic per report job', async () => {
  const saved = storage(), sent = [];
  const groups = [{title:'Production',chatId:'-1'}, {title:'Testing Bots',chatId:'-2',threadId:42}];
  const notify = (target,text) => sent.push({target,text});
  const payload = {mode:'actual',end:'2026-12-07',issues:[
    {file:'HTML',block:'Комментарий',stage:'проверка данных',reason:'Нет подтверждённых данных'},
  ]};
  await reportAlert(saved,'test-job',groups,payload,notify);
  await reportAlert(saved,'test-job',groups,payload,notify);
  assert.equal(sent.length,1);
  assert.equal(sent[0].target.chatId,'-2');
  assert.equal(sent[0].target.threadId,42);
  assert.match(sent[0].text,/2026-12-07.*HTML.*Комментарий.*проверка данных.*Нет подтверждённых данных/s);
});

test('no alert is sent if the diagnostic group cannot be identified uniquely', async () => {
  const notify = () => assert.fail('Unexpected Telegram send');
  for (const targets of [[],[{title:'Testing Bots',chatId:'-1'},{title:'Testing Bots',chatId:'-2'}]]) {
    const saved = storage();
    const result = await reportAlert(saved,'test-job',targets,{mode:'forecast',end:'2026-12-07',issues:[
      {file:'PNG',block:'График',stage:'сборка',reason:'ValueError'},
    ]},notify);
    assert.equal(result.status,'unconfigured');
    assert.equal(saved.size,1);
  }
});
