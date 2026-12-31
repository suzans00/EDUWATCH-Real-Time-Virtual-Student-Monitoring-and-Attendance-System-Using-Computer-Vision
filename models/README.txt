Face models used by EDUWatch (from the OpenCV Model Zoo, https://github.com/opencv/opencv_zoo)

face_detection_yunet_2023mar.onnx     YuNet face detector                (MIT licence)
face_recognition_sface_2021dec.onnx   SFace face recognition, 128-d      (Apache-2.0 licence)

trainer.yml is created automatically: the LBPH recogniser (report baseline), trained from dataset/.
If the .onnx files are missing, EDUWatch falls back to Haar Cascade + LBPH.
