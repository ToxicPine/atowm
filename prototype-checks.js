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
    assert(sim.state.taskCount===1&&sim.state.turns===1,'background workspace did not launch once');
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
    sim.recover();assert(sim.state.taskCount===1&&sim.state.turns===1,'receipt did not launch exactly once');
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
  const get=q=>root.querySelector(q);
  const key=(key,options={})=>document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key,bubbles:true,cancelable:true,...options}));
  function search(value){
    const field=get('[data-search]');field.value=value;field.dispatchEvent(new Event('input',{bubbles:true}));
  }
  const command=()=>get('.hist-text code:last-child')?.textContent;
  for(const variant of ['field','destination']){
    select('history',variant);
    assert(get('.position').textContent==='1/6'&&command().includes('codex resume'),'missing proposed entry');
    get('#ta-jump').click();
    assert(get('.position').textContent==='1/5'&&command().startsWith('kitty -- atowm-action-codex'),'current History');
    key('ArrowUp');assert(get('.position').textContent==='5/5'&&get('.hist-list').scrollTop>0,'arrow wrapping and scroll');
    key('ArrowDown');assert(get('.hist-list').scrollTop===0,'first item reveal');
    key('PageDown');assert(get('.position').textContent==='5/5','page down');
    key('Home');key('ArrowDown');
    assert(command()==='on-remote --cwd /home/alex/src/atowm -- nvim build.log','SSH argv');
    key('Tab');assert(document.activeElement===get('[data-action="resume"]'),'resume focus');
    key('Tab');assert(document.activeElement===get('.hist .x'),'close focus');
    key('Tab',{shiftKey:true});assert(document.activeElement===get('[data-action="resume"]'),'backward tab');
    key('ArrowDown');assert(document.activeElement===get('[data-search]')&&command().endsWith('release.md'),'keyboard selection');
    search('STAGING api');assert(command().includes('journalctl'),'host search');
    search('atowm/a97f46');assert(command().startsWith('kitty'),'branch search');
    search('no such workspace');assert(get('[data-action="resume"]').disabled&&!command(),'no matches enabled');
    key('Enter');assert(sim.state.history&&!sim.state.resumes,'empty selection activated');
    search('devbox');assert(get('.position').textContent==='1/1','devbox fixture');
    key('Enter');assert(sim.state.active.ssh==='ssh alex@devbox'&&sim.state.active.command.endsWith('build.log')&&sim.state.turns===0,'saved editor launched Codex');
    get('#ta-history').click();key('Escape');assert(sim.state.terminal&&!sim.state.history,'Esc lost prior workspace');
    select('history-empty',variant);assert(get('.hist-empty').textContent==='No workspace history yet'&&get('[data-action="resume"]').disabled,'empty history');
    for(const s of sim.scenarios.filter(s=>s.failure)){
      select(s.id,variant);assert(sim.state.notice&&sim.state.history&&!sim.state.resumes,'failed launch dismissed history');
      sim.recover();key('Enter');assert(sim.state.resumes===1&&sim.state.terminal&&sim.state.turns===0,'failed launch recovery');
    }
    select('history-offline',variant);const offlineId=sim.state.active.id;
    get('#ta-recovery [data-action="recover"]').click();
    assert(sim.state.active.id===offlineId&&sim.state.resumes===1&&sim.state.turns===1&&sim.state.terminalKind==='resumed','offline replay');
    select('history',variant);
    get('#ta-origin').value='local';get('#ta-reset').click();assert(sim.state.phase==='desktop'&&!sim.state.taskCount,'desktop reset');
    get('#ta-invoke').click();assert(get('[data-editor]')&&sim.state.target==='local','desktop shortcut');
    sim.setTarget('buildbox',false);sim.checkTarget(true);
    const editor=get('[data-editor]');editor.value='Inspect the lint failures';editor.dispatchEvent(new Event('input',{bubbles:true}));sim.analyze(true);
    sim.submit(true);const task=sim.state.launch;
    assert(task.ssh==='ssh -p 2222 alex@buildbox'&&task.title==='Inspect the lint failures','target identity');
    get('#ta-history').click();assert(command()===task.command&&get('.hist-row strong').textContent===task.title,'saved task missing');
    search('buildbox lint');assert(get('.position').textContent==='1/1','remote command search');
    key('Escape');get('#ta-invoke').click();assert(sim.state.target==='local','origin changed after background Start');
    key('r',{metaKey:true});assert(sim.state.history&&command()===task.command,'Super+R or mutated launch');
    get('[data-index="1"]').click();assert(sim.state.history&&command().startsWith('kitty'),'single click resumed');
    get('[data-index="0"]').click();get('[data-index="0"]').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}));
    assert(sim.state.terminal&&sim.state.active===task&&sim.state.turns===1&&sim.state.resumes===1,'double-click replayed or changed host');
    select('worktree',variant);sim.submit(true);sim.action('history');
    assert(command().includes('/.atowm/worktrees/')&&get('.hist-row').textContent.includes('atowm/ab12cd34ef56'),'worktree not saved');
    select('local',variant);sim.submit(true);sim.action('history');
    assert(command().startsWith('kitty -- atowm-action-codex resume')&&!sim.state.launch.ssh,'local launch misrouted');
  }
  for(const variant of ['field','destination']) {
    for(const scenarioName of ['attention','local-attention','remote','local']) {
      select(scenarioName,variant);
      const form=get('.dialog'),summary=get('.summary').textContent,foot=get('.footer').textContent;
      const size=form.getBoundingClientRect();
      const originalTimeout=window.setTimeout;
      let finish;
      try {
        window.setTimeout=(fn,ms)=>{if(ms===1400){finish=fn;return 0;}return originalTimeout(fn,ms);};
        get('[data-action="submit"]').click();
        assert(sim.state.busy&&form.inert&&get('.dialog')===form,'Start replaced the form');
        assert(form.querySelectorAll('button:enabled,input:enabled,textarea:enabled,select:enabled').length===0,'interactive frozen form');
        assert(!form.textContent.includes('Preparing')&&get('.footer').textContent===foot&&get('.summary').textContent===summary,'progress changed frozen summary or shortcuts');
        assert(form.getBoundingClientRect().height===size.height&&form.getBoundingClientRect().top===size.top,'dialog moved');
        sim.action('close');sim.action('history');sim.submit(true);assert(sim.state.busy&&!sim.state.taskCount,'duplicate Start');
      } finally {window.setTimeout=originalTimeout;}
      finish();
      assert(!get('.dialog')&&!get('.window')&&sim.state.phase==='desktop'&&sim.state.turns===1&&sim.state.taskCount===1,'unexpected focus change on launch');
      if(scenarioName.includes('attention')) {
        const entry=sim.state.launch;
        assert(get('.preview')&&get('.preview').textContent.includes('Codex needs your input.'),'attention missing');
        get('.preview').dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}));
        assert(!get('.preview')&&!sim.state.terminal&&sim.state.message,'hiding preview dismissed message or switched desktops');
        get('.bell').click();assert(get('.inbox')&&!sim.state.terminal,'notification switched without user choice');
        key('Escape');assert(!sim.state.terminal&&!sim.state.inbox,'closing inbox switched workspace');
        get('#ta-inbox').click();
        const filter=get('[data-inbox-search]');filter.value='missing';filter.dispatchEvent(new Event('input',{bubbles:true}));
        assert(!get('.activate'),'unmatched notification actionable');
        const searchAgain=get('[data-inbox-search]');searchAgain.value='codex sidebar';searchAgain.dispatchEvent(new Event('input',{bubbles:true}));
        key('Enter');
        assert(sim.state.terminal&&sim.state.active===entry&&sim.state.turns===1&&!get('.window')&&!get('.inbox'),'wrong switch or repeated turn');
        assert(get('.rail-row.active').textContent.includes(entry.title),'switched sidebar missing');
      } else {
        assert(!get('.preview')&&!get('.notice'),'routine launch announced');
        get('.rail').click();get('.group.working').click();get('[data-action="open-task"]').click();
        assert(sim.state.active===sim.state.launch&&sim.state.terminal&&sim.state.turns===1,'working group routing');
      }
    }
    select('attention',variant);sim.submit(true);get('.preview').click();key('Delete');
    assert(!get('.activate')&&get('.hist-empty').textContent==='No notifications'&&!sim.state.terminal,'Delete switched workspace');
    select('staging-failed',variant);const draft=sim.state.draft;
    assert(get('.preview')&&!get('.dialog .feedback')&&!get('.dialog').inert&&get('[data-editor]').value===draft,'failure changed draft or stayed frozen');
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
