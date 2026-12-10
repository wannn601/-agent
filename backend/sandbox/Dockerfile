FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8

# 只装数据分析所需依赖，不包含任何网络/系统工具
RUN pip install --no-cache-dir pandas==2.2.3 numpy==2.1.3 openpyxl==3.1.5

COPY runner.py /opt/runner.py

WORKDIR /data
# 默认执行挂载进来的脚本；也可用 docker run ... python /data/script.py 覆盖
CMD ["python", "/data/script.py"]
