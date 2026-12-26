// Keep Next's own signal handlers. The supervisor closes the inherited pipe
// to request the same cleanup from a detached Windows process.
const cli = process.argv[2];
process.argv.splice(1, 2, cli);
process.stdin.resume();
process.stdin.on('end', () => {
  if (!process.emit('SIGINT', 'SIGINT')) process.exit(0);
});
require(cli);
