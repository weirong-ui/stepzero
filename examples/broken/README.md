# 一个会挡住访客的 README

照着下面敲第一条就会卡住。

```bash
make build
python scripts/train.py --config configs/app.yaml
kubectl apply -f deploy/operator.yaml
cd docs && npm install
docker run -v $(pwd):/app --env TOKEN=<YOUR_TOKEN> your-image:latest
```

149 个用例全绿。
