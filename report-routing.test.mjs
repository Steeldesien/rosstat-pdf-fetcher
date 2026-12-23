import test from 'node:test';
import assert from 'node:assert/strict';
import {deliverWeeklyReport,reportDestinations} from './report-routing.mjs';

test('Treasury receives PNG and TestingBots receives all weekly attachments', () => {
  const treasury = {chatId:'-1',title:'Казначейство УБРиР',mode:'full'};
  const testing = {chatId:'-2',title:'TestingBots',threadId:42};
  const restricted = {chatId:'-3',title:'Казначейство УБРиР',mode:'actual_png'};
  const other = {chatId:'-4',title:'Казна, резерв',mode:'full'};
  const groups = [treasury, restricted, other];
  assert.deepEqual(reportDestinations('short',testing,groups),[testing]);
  assert.deepEqual(reportDestinations('full',testing,groups),[testing]);
  assert.deepEqual(reportDestinations('png',testing,groups),[treasury,testing]);
  assert.deepEqual(reportDestinations('summary',testing,groups),[treasury,testing]);
  for (const kind of ['short','full','png','summary']) {
    assert.deepEqual(reportDestinations(kind,testing,groups,{forecast:true}),[testing]);
    assert.deepEqual(reportDestinations(kind,treasury,groups,{forecast:true}),[]);
  }
  assert.deepEqual(reportDestinations('pdf',testing,groups),[]);
  assert.deepEqual(reportDestinations('png',null,groups),[treasury]);
  assert.deepEqual(reportDestinations('full',testing,[{...testing,chatId:'-5'}]),[]);
  assert.deepEqual(reportDestinations('png',testing,[...groups,{...treasury,chatId:'-6'}]),[testing]);
  assert.deepEqual(reportDestinations('png',testing,[{...testing,title:'Testing bots'}]),[testing]);
});

test('Telegram retries do not duplicate the PNG in either group', async () => {
  const saved=new Map(),sent=[];
  const store={get:key=>saved.get(key),put:(key,value)=>saved.set(key,value)};
  const targets=[{chatId:'-1'},{chatId:'-2',threadId:42}];
  const file={name:'summary.png',bytes:Buffer.from('89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c020000000b4944415478da6364f80f00010501012718e3660000000049454e44ae426082','hex')};
  const send=async (target,payload)=>{
    sent.push([target.chatId,target.threadId,payload.fileId??payload.name]);
    return {document:{file_id:'telegram-png'}};
  };
  const args=[store,'job','b'.repeat(64),'png'];
  assert.equal((await deliverWeeklyReport(...args,null,targets,send)).status,'needs_file');
  assert.equal((await deliverWeeklyReport(...args,file,targets,send)).status,'completed');
  assert.equal((await deliverWeeklyReport(...args,null,targets,send)).status,'completed');
  assert.deepEqual(sent,[['-1',undefined,'summary.png'],['-2',42,'telegram-png']]);
});
