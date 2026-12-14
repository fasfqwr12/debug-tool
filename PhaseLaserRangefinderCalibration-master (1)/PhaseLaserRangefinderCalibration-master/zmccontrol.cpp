#include "zmccontrol.h"
#include <QDebug>
#include <QCoreApplication>
#include <QThread>
#include <QMessageBox>
#include <QTcpSocket>
#include "zmotion.h"
#include "zauxdll2.h"

ZMCControl::ZMCControl(QObject *parent) : QObject(parent)
{

}


//连接设备
int ZMCControl::DeviceConnection(char *ip)
{
    int ret = ZAux_OpenEth(ip,&handle);
    if (ERR_SUCCESS != ret)
    {
        handle = NULL;
        return 0;
    }
    return 1;
}


//断开连接
int ZMCControl::DisConnect(){
    ZAux_Close(handle);
    handle = NULL;
    return 1;
}


//轴参数设置
int ZMCControl::SetMotionParameters()
{
    if(handle==NULL)
    {
        QMessageBox::information(NULL,"提示","设备连接出错");
        return 0;
    }
//轴0
//    设定轴类型 1-脉冲轴类型
    ZAux_Direct_SetAtype(handle, 0, 1);
//    #设定脉冲模式及逻辑方向（脉冲+方向）
    ZAux_Direct_SetInvertStep(handle, 0, 0);
//    #设置脉冲当量	1表示以一个脉冲为单位 ，设置为1MM的脉冲个数，这度量单位为MM
    ZAux_Direct_SetUnits(handle, 0, 500);
//    #设置起始速度
    ZAux_Direct_SetLspeed(handle, 0, 0);
//    # 设置速度
    ZAux_Direct_SetSpeed(handle, 0, 50);
//    # 设置爬行速度
    ZAux_Direct_SetCreep(handle, 0, 50);
//    # 设置加速度
    ZAux_Direct_SetAccel(handle, 0, 500);
//    # 设置减速度
    ZAux_Direct_SetDecel(handle, 0, 500);
//    # 设置S曲线
    ZAux_Direct_SetSramp(handle, 0, 10);

    float Units0,Speed0;
    ZAux_Direct_GetUnits(handle, 0, &Units0);
    ZAux_Direct_GetSpeed(handle, 0, &Speed0);
    if(Units0 != 500){
        QMessageBox::information(NULL,"提示","0轴脉冲当量参数设置失败");
        return 0;
    }
    if(Speed0 != 50){
        QMessageBox::information(NULL,"提示","0轴速度参数设置失败");
        return 0;
    }
    return 1;
}


//轴绝对运动
int ZMCControl::AbsoluteMotion(int axle , int pulse)
{
    qDebug()<<"轴绝对运动"<<axle <<pulse;

//    if(handle==NULL)
//    {
//        QMessageBox::information(NULL,"提示","设备连接出错");
//        return 0;
//    }

//    if(OperatingLicense == 1){
//        QMessageBox::information(NULL,"提示","急停状态");
//        return 0;
//    }

//    float Units0,Speed0;
//    ZAux_Direct_GetUnits(handle, 1, &Units0);
//    ZAux_Direct_GetSpeed(handle, 1, &Speed0);
//    if(Units0 != 1){
//        QMessageBox::information(NULL,"提示","速度参数错误,禁止运动");
//        return 0;
//    }
//    if(Speed0 != 40000){
//        QMessageBox::information(NULL,"提示","速度参数错误,禁止运动");
//        return 0;
//    }

//    ZAux_Direct_Single_MoveAbs(handle,axle,pulse);

//    ZAux_Direct_GetIfIdle(handle,axle, &ifIdle);
//    while(ifIdle == 0){
//        QCoreApplication::processEvents(QEventLoop::AllEvents, 100);
//        ZAux_Direct_GetIfIdle(handle,axle, &ifIdle);
//    }
    return 1;
}


//轴复位
int ZMCControl::Reset(int axle)
{
    if(handle==NULL)
    {
        QMessageBox::information(NULL,"提示","设备连接出错");
        return 0;
    }

    if(OperatingLicense == 1){
        QMessageBox::information(NULL,"提示","急停状态");
        return 0;
    }

    float Units0,Speed0;
    ZAux_Direct_GetUnits(handle, 1, &Units0);
    ZAux_Direct_GetSpeed(handle, 1, &Speed0);
    if(Units0 != 1){
        QMessageBox::information(NULL,"提示","速度参数错误,禁止运动");
        return 0;
    }
    if(Speed0 != 40000){
        QMessageBox::information(NULL,"提示","速度参数错误,禁止运动");
        return 0;
    }

    ZAux_Direct_Single_Datum(handle,axle,8);

    ZAux_Direct_GetIfIdle(handle,axle, &ifIdle);

    while(ifIdle == 0){
        QCoreApplication::processEvents(QEventLoop::AllEvents, 100);
        ZAux_Direct_GetIfIdle(handle,axle, &ifIdle);
    }
    return 1;
}


//轴急停
int ZMCControl::AxisEmergencyStop()
{

    ZAux_Direct_Rapidstop(handle,2);

    ZAux_Direct_GetIfIdle(handle,0, &ifIdle);
    while(ifIdle == 0){
        QCoreApplication::processEvents(QEventLoop::AllEvents, 100);
        ZAux_Direct_GetIfIdle(handle,0, &ifIdle);
    }

    ZAux_Direct_GetIfIdle(handle,1, &ifIdle);
    while(ifIdle == 0){
        QCoreApplication::processEvents(QEventLoop::AllEvents, 100);
        ZAux_Direct_GetIfIdle(handle,1, &ifIdle);
    }
    return 1;
}


//获取轴位置
float ZMCControl::GetCurPos(int axle){
    float pos;
    ZAux_Direct_GetDpos(handle,axle,&pos);
    return pos;
}


//获取IN口状态
unsigned int ZMCControl::GetInState(int interface){
    unsigned int in_value;
    ZAux_Direct_GetIn(handle, interface, &in_value);
    return in_value;
}

//获取OUT口状态
unsigned int ZMCControl::GetOutState(int interface){
    unsigned int Out_value;
    ZAux_Direct_GetOp(handle, interface, &Out_value);
    return Out_value;
}

//设置OUT口状态
int ZMCControl::SetOutState(int interface, int state){
    return ZAux_Direct_SetOp(handle, interface, state);
}


