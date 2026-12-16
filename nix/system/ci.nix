# CI area: the runner-up pool (`runner-up@<repo>`, its slice and image timers), the retired CI pool,
# Docker and Forgejo.
{
  crewship.ported = [ "retire_dispatcher.yml" ];
  crewship.tasks = [ "ci_pool_retired.yml" "runner_up.yml" "docker.yml" "forgejo.yml" ];
}
