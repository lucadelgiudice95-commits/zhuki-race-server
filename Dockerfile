FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py titoli.json ./
USER 65534:65534
EXPOSE 8765
CMD ["python", "-u", "stanze_amici.py", "--host", "0.0.0.0"]
