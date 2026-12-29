FROM python:3.14-slim
# mysqlclient has no wheel for Linux
RUN apt-get update -qq && apt-get install -y -qq wrk gcc pkg-config default-libmysqlclient-dev >/dev/null && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /
RUN pip install -q --root-user-action=ignore --disable-pip-version-check --only-binary :all: --no-binary mysqlclient -r /requirements.txt
COPY *.whl /
RUN pip install -q --root-user-action=ignore --disable-pip-version-check --no-deps /*.whl
COPY project load.py /project/
WORKDIR /project
