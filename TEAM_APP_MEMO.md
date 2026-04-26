==☀️Team App🔮==
Team of agents solves tasks
Participants:
1. Agents: 
   + wizard Erasmus -- planning, supervising, synthesing, follow-ups.
   + magic rat Fenrus -- reviewing, follow-ups.
   + workers -- planning subtasks, implementing subtasks.

  2. User - prompts, follow-ups, supervising.

==The flow ==
🌈🍀
1. User gives selects params - launcher (AI on which agents are based), Fenrus launcher.
2. User gives a task in common chat.
3. Erasmus does initial planning. How to do the task, how to subdivide it, how many workers needed - from 1 to 7 workers, Erasmus may the number change on follow-ups or observations if needed.
4. Fenrus reviews the plan, make suggestions to Erasmus or tells to proceed with the plan.
5. Planning and reviewing may repeat 3 times. 4-th version of plan is accepted automatically.
6. Subtasks are given to workers.
7. Workers plan subtasks implementing. 
8. Erasmus may comment the plans.
9. Fenrus reviews the plans.
10.  Planning and reviewing may repeat 3 times. 4-th version of plan is accepted automatically.
11. Workers implement the tasks.
12. Erasmus supervises - may give comments, suggest corrections or other approach. May stop, restart workers, change their params - model, level of effort, mode (planning, working), call any commands of agents.
13. Subtasks finished
14. Erasmus synthesises the result.
15. Fenrus reviews the result.
16. Fenrus or user may give a follow-up - in that case the whole flow starts again from point one. Worker coun t may change, their context cleared or compacted.
User may write a comment in common chart or in specific agent's terminal at any time. And also call a command in terminal, same way as Erasmus. So user also supervises planning and working as Erasmus does and may give follow-ups as Fenrus does. But such actions from user should be minimizes - actions, pro-activity from Erasmus and Fenrus are prefered. User shouldn't need to type "go on" or give permissions or point on obvios mistake or ignorance - that all Erasmus or Fenrus should do.

==Typical problems==
1. Wrong states of agents: a) waiting or paused while should be  working, reviewing, planning, supervising, synthesing; b) working while should be reviewing, planning or supervising or synthesing. 
2. Stuck - a) doing nothing although  state indicates activity b) asking question or permission - should be answered by system automatically or by supervisor (Fenrus and Erasmus also supervise each other. 
    3.  UI unresponsive. UI should be always responsive to the user. It is just the shell around real team app core. 
    4. Agents forget about their roles or known tools, information, permissions. 
Agents have the whole access to inner processes of each as in powershell terminals of Claude or Codex sessions and can fully control each other states and actions. 
Also agents have access to DAB, visual automation utility and gui app harness and can click buttons and take screen captures, call and fully control apps on their own.

Problems often happen on session  restore, but in usual flow too.
It is preferred 1. to avoid such situations at all by correct app logic, 2. still in case they happen the app should resolve them automatically. 3. In case system can't resolve it, supervisors should note and resolve.
 A note in run log with problem description should be saved.