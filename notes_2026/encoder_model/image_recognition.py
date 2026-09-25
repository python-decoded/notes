# git clone https://github.com/r33drichards/laya-vision
# pip install -e ./laya-vision torchvision pillow

import laya
from PIL import Image

agent = laya.load_vlm("thaitea/laya-vision")

for i in [1, 2, 3, 4, 5, 6]:
    file_name = f"pic{i}.png"
    image = Image.open(file_name)

    result = agent.predict(
        {"image": image},
        {
            "category": {
                "type": "choice",
                "instructions": "What object is in this image?",
                "criteria": ["car", "truck", "minivan", "cat", "human"]
            }
        }
    )

    answer = result["answers"]["category"]
    print(f"'{file_name}'  Class: {answer['choice']}, "
          f"Confidence {answer['confidence']}")
    print("Probabilities:", *answer["probabilities"].items(), sep="\n")
    print()
