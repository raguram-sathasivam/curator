"""Every limit Curator uses, in one place."""

MAX_LLM_CALLS = 12                     # LLM calls per run; the run stops after this many
MAX_HEADLINES_PER_SOURCE = 20          # headlines the LLM sees from one source
MAX_TITLE_CHARS = 200                  # longer titles are cut before the LLM sees them
MAX_FEED_STORIES = 10                  # stories in the final feed
RECENT_DAYS = 3                        # stories older than this need to be exceptionally relevant
MAX_OLDER_HEADLINES_PER_SOURCE = 3     # headlines older than RECENT_DAYS sent per source (quiet sources shrink)
MAX_REASON_CHARS = 200                 # the one-line reason per story
MAX_ARTICLE_CHARS = 3000               # article text the LLM gets from read_article
MAX_ARTICLE_DOWNLOAD_BYTES = 2_000_000 # stop downloading a page after this much
MAX_REDIRECTS = 5                      # redirects read_article follows (each one re-checked)
MAX_FEEDBACK_TOPIC_CHARS = 80          # length of a feedback topic (votes, publish_feed)
HTTP_TIMEOUT_SECONDS = 15              # per request to a news site (the HN API can take 6-8 s)
LLM_TIMEOUT_SECONDS = 60               # per request to OpenRouter
LLM_RETRY_DELAY_SECONDS = 2            # wait before the single retry on 429/5xx/network errors
