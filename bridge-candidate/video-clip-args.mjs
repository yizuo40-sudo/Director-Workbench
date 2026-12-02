// Adapt V2's independent 3-15 second shots to the existing Workbench routes.
// The storyboard route accepts 3-8 seconds; its single-segment route supports
// preset render lengths up to 15 seconds. The editor retains the target length.
export function workbenchVideoArgs(args) {
  if (args.shots.length !== 1) {
    if (args.shots.some(shot => shot.duration > 8)) {
      throw new Error('Submit each 9-15 second clip separately through the Agent batch scheduler.');
    }
    return args;
  }
  const shot = args.shots[0];
  if (!Number.isInteger(shot.duration) || shot.duration < 3 || shot.duration > 15) {
    throw new Error('Independent clip duration must be 3-15 seconds.');
  }
  const duration = [5, 8, 10, 15].find(seconds => seconds >= shot.duration);
  if (shot.duration <= 8) return {...args, duration};
  const contract = `Opening frame: ${shot.start_state}\nAction: ${shot.action}\nRequired visible result: ${shot.completion_evidence}\nEnd frame: ${shot.end_state}\n${shot.positive_constraints || ''}`;
  return {...args, dialogue_lines: shot.dialogue_lines || [], duration, shots: [], prompt: `${args.prompt}\n${contract}`.slice(0, 12000)};
}
