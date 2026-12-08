# CI area: the runner-up pool (`runner-up@<repo>`, its slice and image timers), the retired CI pool,
# the Cloudflare runner, Docker and Forgejo.
{
  crewship.tasks = [ "ci_pool_retired.yml" "runner_up.yml" "cloudflare_runner.yml" "docker.yml" "forgejo.yml" ];
}
