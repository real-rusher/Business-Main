FROM apify/actor-python:3.13

COPY --chown=myuser:myuser requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=myuser:myuser eu_design_watch ./eu_design_watch
RUN python -m compileall -q eu_design_watch

CMD ["python", "-m", "eu_design_watch"]
