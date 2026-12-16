import test from 'node:test';
import assert from 'node:assert/strict';
import {deliverWeeklyReport,reportDestinations} from './report-routing.mjs';

test('active Treasury and TestingBots receive the short HTML, and only TestingBots receives other files', () => {
  const treasury = {chatId:'-1',title:'Казначейство УБРиР',mode:'full'};
  const testing = {chatId:'-2',title:'TestingBots',threadId:42};
  const restricted = {chatId:'-3',title:'Казначейство УБРиР',mode:'actual_png'};
  const other = {chatId:'-4',title:'Казна, резерв',mode:'full'};
  const groups = [treasury, restricted, other];
  assert.deepEqual(reportDestinations('short',testing,groups),[treasury,testing]);
  assert.deepEqual(reportDestinations('full',testing,groups),[testing]);
  assert.deepEqual(reportDestinations('png',testing,groups),[testing]);
  assert.deepEqual(reportDestinations('pdf',testing,groups),[]);
  assert.deepEqual(reportDestinations('png',null,groups),[]);
  assert.deepEqual(reportDestinations('full',testing,[{...testing,chatId:'-5'}]),[]);
  assert.deepEqual(reportDestinations('short',testing,[...groups,{...treasury,chatId:'-6'}]),[testing]);
  assert.deepEqual(reportDestinations('png',testing,[{...testing,title:'Testing bots'}]),[testing]);
});

test('Telegram retries do not duplicate the short HTML in either group', async () => {
  const saved=new Map(),sent=[];
  const store={get:key=>saved.get(key),put:(key,value)=>saved.set(key,value)};
  const targets=[{chatId:'-1'},{chatId:'-2',threadId:42}];
  const file={name:'short.html',bytes:new TextEncoder().encode('<!doctype html><html>report</html>')};
  const send=async (target,payload)=>{
    sent.push([target.chatId,target.threadId,payload.fileId??payload.name]);
    return {document:{file_id:'telegram-html'}};
  };
  const args=[store,'job','b'.repeat(64),'short'];
  assert.equal((await deliverWeeklyReport(...args,null,targets,send)).status,'needs_file');
  assert.equal((await deliverWeeklyReport(...args,file,targets,send)).status,'completed');
  assert.equal((await deliverWeeklyReport(...args,null,targets,send)).status,'completed');
  assert.deepEqual(sent,[['-1',undefined,'short.html'],['-2',42,'telegram-html']]);
});
