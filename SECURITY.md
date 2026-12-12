# Security policy

## Reporting a vulnerability

Please do not report a security problem in a public issue, pull request or discussion.

Report it privately through GitHub's private vulnerability reporting: open the repository's **Security** tab and choose **Report a vulnerability**, or go straight to <https://github.com/localazy/awesome-localization-skills/security/advisories/new>. Describe the problem, the affected skill or script, and the steps to reproduce it. We answer there, keep you informed while we fix it, and credit you in the advisory if you want.

## Supported versions

Only the latest release receives fixes. Install from the `stable` branch or the newest `v` tag to get it.

## Scope

The skills are instructions and standard-library Python scripts that run with your agent's permissions. In scope: a script that writes where it should not, leaks a key or token, runs something it was not asked to, or treats file content as instructions; and a skill whose instructions lead an agent to do any of these. Out of scope: problems of the agents that load the skills and of the translation tools the skills mention.
