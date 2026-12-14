#include "MESDataUploadThread.h"
#include "MesDataManger.h"
#include <QThread>
#include <QApplication>
#include <QDir>
#include <QDebug>
#include <QFileSystemWatcher>
#include <QTextStream>



MESDataUploadThread::MESDataUploadThread(QObject *parent) : QObject(parent)
{
    connect(this,SIGNAL(sigScanFolderFiles()),this,SLOT(slotScanFolderFiles()));
}

void MESDataUploadThread::slotScanFolderFiles(){
    while(MESDataUploadFlag){
        WaitingLastFile = {};
        QString strPath = QDir::currentPath() + "/data";
        QDir dir(strPath);
        if(!dir.isEmpty())
        {
            QStringList list = dir.entryList(QDir::Files);
            foreach (QFileInfo file, list)
            {
                if(file.fileName().split(".").back()=="txt")
                {
                    if(!file.fileName().contains("已完成上传")){
                        if(file.fileName().contains("待上传")){
                            WaitingLastFile << file.fileName();
                        }
                    }
                }
            }
        }
        if(WaitingLastFile.size() != 0){
            qDebug()<<WaitingLastFile;
            FileUpload();
        }
        QThread::msleep(1000);
    }
}


void MESDataUploadThread::FileUpload(){
    for(int i = 0; i < WaitingLastFile.size(); i++){
        if(MESDataUploadFlag == false){
            return;
        }
        bool UploadResults = 1;
        QString Path = QDir::currentPath() + "/data/" + WaitingLastFile[i];

        QStringList TestingInformationList = WaitingLastFile[i].split(".")[0].split("@")[0].split("-");

        QString TestingItem = TestingInformationList[0];
        QString TestingTime = TestingInformationList[1] + "-" + TestingInformationList[2] + "-" + TestingInformationList[3] + "-" + TestingInformationList[4] + ":" + TestingInformationList[5] + ":" + TestingInformationList[6];

        QList<int> TestingItemList = {0,0};

        if(TestingItem.contains("标定")){
            TestingItemList[0] = 1;
        }

        if(TestingItem.contains("测试")){
            if(TestingItemList[0] == 0){
                TestingItemList[1] = 1;
            }
            else{
                TestingItemList[1] = 3;
            }
        }

        QFile file(Path);
        if (!file.open(QIODevice::ReadWrite | QIODevice::Text)){
            qDebug() << "无法打开文件" << Path;
            continue;
        }

        QTextStream in(&file);

        QStringList ParameterList;
        while (!in.atEnd()) {
            QString line = in.readLine();
            ParameterList << line;
        }

        if(ParameterList.size() == 0){
             qDebug() << "列表为空";
             continue;
        }

        QStringList HeaderInformationList = ParameterList[0].split(":");
        FStationName = HeaderInformationList[0];
        FMachineCode = HeaderInformationList[1];
        FCheckUser = HeaderInformationList[2];

        for(int num = 1; num < ParameterList.size(); num++){
            if(ParameterList[num].contains("角度数据已上传")){
                continue;
            }
            QStringList ParameterListSplit1 =  ParameterList[num].split("@");
            QString FSN = ParameterListSplit1[0];

            QString FResult;
            QString FNote;

            QString CalibrationNote;
            QString CalibrationResult;
            QList<QString> CalibrationResultList;
            QList<QString> CalibrationTestList;

            QString TestNote;
            QString TestResult;
            QList<QString> TestResultList;
            QList<QString> TestList;
            QList<QString> TestErrorStandardList;

            if(TestingItemList[0] != 0){
                CalibrationTestList = ParameterListSplit1[TestingItemList[0]].split("||")[0].split(",");
                CalibrationResultList = ParameterListSplit1[TestingItemList[0]].split("||")[1].split(",");
                CalibrationResult = ParameterListSplit1[TestingItemList[0]+1];
                if(CalibrationResult == "NG"){
                    for(int i = 0; i < CalibrationTestList.size(); i++){
                        if(CalibrationResultList[i] == "NG"){
                            CalibrationNote += QString("%1M ").arg(CalibrationTestList[i]);
                        }
                    }
                    CalibrationNote += "标定失败";
                }
            }
            else {
                CalibrationNote = "未测试该项";
                CalibrationResult = "NO";
            }


            if(TestingItemList[1] != 0){
                TestList = ParameterListSplit1[TestingItemList[1]].split("||")[0].split(",");
                TestResultList = ParameterListSplit1[TestingItemList[1]].split("||")[1].split(",");
                TestErrorStandardList = ParameterListSplit1[TestingItemList[1]].split("||")[2].split(",");
                TestResult = ParameterListSplit1[TestingItemList[1]+1];
                if(TestResult == "NG"){
                    for(int i = 0; i < TestList.size(); i++){
                        if(qAbs(TestResultList[i].toFloat() - TestList[i].toFloat())  > TestErrorStandardList[i].toFloat()){
                            TestNote += QString("%1M ").arg(TestList[i]);
                        }
                    }
                    TestNote += "误差超出范围";
                }
            }
            else {
                TestNote = "未测试该项";
                TestResult = "NO";
            }


            if(CalibrationResult == "NG" or TestNote == "NG"){
                FResult = "NG";
                if(CalibrationResult == "NG"){
                    FNote += "标定测试不通过 ";
                }
                if(TestNote == "NG"){
                    FNote += "精度测试不通过 ";
                }
            }
            else{
                FResult = "OK";
                FNote = "";
            }


            try{
                if(MesDataManger::getObj()->Phase_check(FStationName,FMachineCode,TestingTime,FCheckUser,FSN,FResult,FNote,CalibrationNote,CalibrationResult,CalibrationResultList,CalibrationTestList,TestNote,TestResult,TestResultList,TestList,TestErrorStandardList) == false){
                    qDebug() << "编号" << FSN << "测试数据上传失败";
                    UploadResults = 0;
                    break;
                }
                else{
                    ParameterList[num] += "@精度数据已上传";
                }
            }
            catch (const std::exception& e)
            {
                qDebug() << "测试数据上传出现失败: " << e.what();
                UploadResults = 0;
                break;
            }
        }

        file.resize(0);
        file.seek(0);

        QTextStream out(&file);
        for(int num = 0; num < ParameterList.size(); num++){
            out << ParameterList[num] <<endl;
        }

        file.close();

        QString NewName = WaitingLastFile[i].split(".")[0].split("@")[0] + "@已完成上传.txt";

        if(UploadResults){
            file.rename(QDir::currentPath() + "/data/" + WaitingLastFile[i],QDir::currentPath() + "/data/" + NewName);
        }
        else{
            qDebug() << "数据上传出现失败，停止上传";
            emit sigMESUploadError();
            MESDataUploadFlag = false;
            return;
        }
        if(MESDataUploadFlag == false){
            return;
        }
    }
}
