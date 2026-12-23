(() => {
  const root=document.getElementById('ta-prototype');
  const sim=root.simulator;
  const scenario=document.getElementById('ta-scenario');
  const layout=document.getElementById('ta-layout');
  const assert=(value,message)=>{if(!value)throw new Error(message);};
  function select(id,variant='field') {scenario.value=id;layout.value=variant;sim.jump();}
  let checked=0;
  for(const variant of ['field','destination'])for(const s of sim.scenarios) {
    select(s.id,variant);
    const text=document.getElementById('ta-desktop').textContent;
    if(s.title)assert(text.includes(s.title),variant+' '+s.id+': missing error');
    assert(sim.state.taskCount<=1,s.id+': duplicate workspace');
    assert(sim.state.turns<=1,s.id+': duplicate turn');
    if(s.unknown)assert(sim.state.uncertain&&sim.state.blocked,s.id+': unsafe retry');
    if(s.id==='empty-draft')assert(root.querySelector('[data-action="submit"]').disabled,'empty draft enabled');
    if(s.id==='disabled')assert(document.getElementById('ta-invoke').disabled,'disabled invocation offered');
    const draft=sim.state.draft;
    if(s.title)sim.recover();
    if(!['here','skills'].includes(s.recovery))assert(sim.state.draft===draft,s.id+': recovery lost draft');
    checked++;
  }
  for(const variant of ['field','destination']) {
    select('remote',variant);
    sim.submit(true);
    assert(sim.state.taskCount===1&&sim.state.turns===0,'staging started a turn');
    sim.action('open-task');
    assert(sim.state.turns===1,'initial launch did not start');
    sim.action('history');sim.action('resume');sim.action('home');sim.action('open-task');
    assert(sim.state.taskCount===1&&sim.state.turns===1,'resume duplicated initial task');
    select('completion',variant);
    const before=sim.state.draft;
    root.querySelector('[data-editor]').dispatchEvent(new KeyboardEvent('keydown',{key:'Tab',bubbles:true}));
    assert(sim.state.draft===before+' and rerun the suite','Tab failed to accept suffix');
    for(const id of ['commands','skills']) {
      select(id,variant);
      const selected=sim.state.matches[0][0];
      root.querySelector('[data-editor]').dispatchEvent(new KeyboardEvent('keydown',{key:'Tab',bubbles:true}));
      assert(sim.state.draft.includes(selected+' '),id+': Tab failed to insert');
    }
    select('lost-pending',variant);
    const draft=sim.state.draft;
    sim.recover();assert(sim.state.uncertain&&sim.state.taskCount===0,'pending request launched');
    sim.recover();assert(sim.state.taskCount===1&&sim.state.turns===0,'receipt duplicated or started task');
    assert(sim.state.draft===draft,'receipt lost draft');
    select('lost-unknown',variant);sim.recover();sim.recover();sim.submit(true);
    assert(sim.state.taskCount===0&&sim.state.turns===0&&sim.state.uncertain,'unknown request unsafe retry');
    const pendingDraft=sim.state.draft;
    sim.action('close');sim.action('open');sim.setTarget('local');
    assert(sim.state.uncertain&&sim.state.target==='devbox'&&sim.state.draft===pendingDraft,'uncertain request escaped by closing or switching targets');
    select('remote',variant);sim.state.preview=false;sim.submit(true);
    assert(sim.state.taskCount===0&&sim.state.feedback,'pending preview skipped confirmation');
    sim.submit(true);assert(sim.state.taskCount===1,'confirmed destination failed to start');
    select('remote-signout',variant);
    const draft2=sim.state.draft;
    sim.action('open-recovery-terminal');sim.action('run-recovery-command');sim.action('return-from-terminal');
    assert(sim.state.draft===draft2&&sim.state.taskCount===0,'sign-in resubmitted or lost draft');
  }
  const overflow=[];
  for(const variant of ['field','destination'])for(const s of sim.scenarios) {
    select(s.id,variant);
    const width=document.documentElement.clientWidth;
    for(const el of root.querySelectorAll('button,select,input,textarea,.summary,.feedback,.notice,.dialog,.window')) {
      const r=el.getBoundingClientRect();
      if(r.width&&r.right>width+1)overflow.push(variant+':'+s.id+':'+el.tagName);
    }
  }
  assert(!overflow.length,'overflow at '+document.documentElement.clientWidth+': '+overflow.slice(0,10).join(', '));
  console.log('Prototype checks passed: '+checked+' scenario/layout combinations; Tab, confirmation, sign-in, once-only staging, History and reconnect checks; viewport '+document.documentElement.clientWidth);
  document.getElementById('ta-origin').value='local';
  select('remote');
})();
