Recipient: Manager.

Start one Google Ads learning for {{ project }}. The window is {% if start is defined and start and end is defined and end %}{{ start }} to {{ end }}{% else %}the test's own dates{% endif %}.

Chain, short form:

1. This prompt goes to Manager from Herald.
2. Check that a test for {{ project }} is live. If none is, stop silently.
3. Create one marketer assignment with the project and the window, naming the ads-learning skill.
4. The marketer writes the learning file, then sends you a short brief and the file location.
5. Check the figures in the file, then send CoS a brief and the file location.
6. CoS reads the file and sends the owner a short summary with a choice for each suggestion.
7. The owner's yes returns through CoS and Manager, quoted exactly.

If a step is blocked or late, tell CoS promptly.
